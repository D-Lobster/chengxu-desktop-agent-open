import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from urllib.request import ProxyHandler, build_opener
from unittest.mock import patch

from client import rpc

LOCAL_OPENER = build_opener(ProxyHandler({}))


DEV = Path(__file__).resolve().parent


def read_cmd_environment(path):
    values = {}
    for line in Path(path).read_text(encoding="ascii").splitlines():
        match = re.fullmatch(r'set "([^=]+)=(.*)"', line.strip(), re.IGNORECASE)
        if match:
            values[match.group(1)] = match.group(2)
    return values


def tool_result(response):
    result = response["result"]
    return json.loads(result["content"][0]["text"])


class LiveMCPServiceTests(unittest.TestCase):
    def setUp(self):
        self.proxy_env_patch = patch.dict(os.environ, {
            "HTTP_PROXY": "http://127.0.0.1:9",
            "HTTPS_PROXY": "http://127.0.0.1:9",
            "ALL_PROXY": "socks5://127.0.0.1:9",
            "NO_PROXY": "",
            "no_proxy": "",
        })
        self.proxy_env_patch.start()
        self.addCleanup(self.proxy_env_patch.stop)

        secret_dir = DEV / "local-secrets"
        required_secrets = [
            secret_dir / "relay.cmd",
            secret_dir / "agent-a.cmd",
            secret_dir / "client.cmd",
        ]
        if not all(path.is_file() for path in required_secrets):
            setup = subprocess.run(
                [sys.executable, str(DEV / "setup.py")],
                cwd=DEV,
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            if setup.returncode != 0:
                self.fail("Could not initialize test credentials: " + setup.stderr[:2000])

        relay_env = read_cmd_environment(DEV / "local-secrets" / "relay.cmd")
        agent_env = read_cmd_environment(DEV / "local-secrets" / "agent-a.cmd")
        client_env = read_cmd_environment(DEV / "local-secrets" / "client.cmd")
        self.client_token = client_env["DC_CLIENT_TOKEN"]

        tokens = json.loads(relay_env["DC_DEVICE_TOKENS"])
        self.agent_token = agent_env["DC_AGENT_TOKEN"]
        self.assertEqual(tokens["device-a"], self.agent_token)

        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        self.base = f"http://127.0.0.1:{self.port}"

        self.temp = tempfile.TemporaryDirectory(prefix="chengxu-live-mcp-")
        self.workspace = Path(self.temp.name)
        (self.workspace / "hello.txt").write_text("MCP_LIVE_OK", encoding="utf-8")
        self.processes = []

        self.server_log_path = self.workspace / "mcp_server.log"
        with self.server_log_path.open("w", encoding="utf-8") as server_log:
            server = subprocess.Popen(
                [sys.executable, str(DEV / "mcp_server.py"), "--port", str(self.port)],
                cwd=DEV,
                env={**os.environ, **relay_env},
                stdin=subprocess.DEVNULL,
                stdout=server_log,
                stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
            )
        self.processes.append(server)

        agent_local_appdata = self.workspace / "localappdata"
        agent_local_appdata.mkdir()
        agent_home = self.workspace / "agent-home"
        agent_home.mkdir()

        agent = subprocess.Popen(
            [
                sys.executable, str(DEV / "agent.py"),
                "--root", str(self.workspace),
                "--device", "device-a",
                "--server", self.base,
                "--log", str(self.workspace / "agent.log"),
            ],
            cwd=DEV,
            env={
                **os.environ,
                **agent_env,
                "LOCALAPPDATA": str(agent_local_appdata),
                "HOME": str(agent_home),
            },
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        )
        self.processes.append(agent)

        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if server.poll() is not None or agent.poll() is not None:
                self.fail("MCP server or Agent exited during startup")
            try:
                with LOCAL_OPENER.open(self.base + "/healthz", timeout=1) as response:
                    if response.status == 200:
                        break
            except OSError:
                time.sleep(0.1)
        else:
            server_log = self.server_log_path.read_text(encoding="utf-8", errors="replace")[-2000:]
            proxy_names = [
                name for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY")
                if os.environ.get(name)
            ]
            self.fail(
                "HTTP MCP service health check timed out; "
                f"server_pid={server.pid}, server_exit={server.poll()}, "
                f"agent_pid={agent.pid}, agent_exit={agent.poll()}, "
                f"proxy_env_present={proxy_names}, server_log_tail={server_log!r}"
            )

        initialized = rpc(
            self.base,
            self.client_token,
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "live-mcp-test", "version": "1.0"},
            },
        )
        self.assertEqual(initialized["result"]["serverInfo"]["version"], "0.6.0")

        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            status = rpc(
                self.base, self.client_token, "tools/call",
                {"name": "device_status", "arguments": {"device_id": "device-a"}},
            )
            if tool_result(status)["online"]:
                break
            time.sleep(0.1)
        else:
            self.fail("Device Agent did not register with the live Relay")

    def tearDown(self):
        for process in reversed(self.processes):
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
        self.temp.cleanup()

    def call(self, name, arguments):
        return tool_result(rpc(
            self.base,
            self.client_token,
            "tools/call",
            {"name": name, "arguments": arguments},
        ))

    def test_real_http_entrypoint_agent_and_file_operations(self):
        listing = rpc(self.base, self.client_token, "tools/list")
        self.assertEqual(len(listing["result"]["tools"]), 22)

        devices = self.call("list_devices", {})
        self.assertTrue(devices["devices"][0]["online"])

        read = self.call("read_file", {
            "device_id": "device-a",
            "path": "hello.txt",
        })
        self.assertEqual(read["text"], "MCP_LIVE_OK")

        written = self.call("write_file", {
            "device_id": "device-a",
            "path": "created-by-live-mcp.txt",
            "content": "REAL_HTTP_MCP_WRITE_OK",
            "mode": "rewrite",
        })
        self.assertTrue(written["ok"], written)

        reread = self.call("read_file", {
            "device_id": "device-a",
            "path": "created-by-live-mcp.txt",
        })
        self.assertEqual(reread["text"], "REAL_HTTP_MCP_WRITE_OK")

        project = self.workspace / "http-project"
        project.mkdir()
        (project / "firmware.hex").write_text(":00000001FF\\n", encoding="ascii")
        registered = self.call("register_project", {
            "device_id": "device-a",
            "path": "http-project",
            "name": "HTTP Evidence Project",
            "project_type": "embedded",
        })
        self.assertTrue(registered["created"], registered)
        project_id = registered["project"]["id"]

        recorded = self.call("record_evidence", {
            "device_id": "device-a",
            "project_id": project_id,
            "kind": "build",
            "result": "success",
            "summary": "HTTP MCP evidence end-to-end",
            "artifact_path": "firmware.hex",
            "source_tool": "live_http_test",
        })
        self.assertTrue(recorded["ok"], recorded)
        self.assertEqual(len(recorded["evidence"]["sha256"]), 64)

        evidence = self.call("list_evidence", {
            "device_id": "device-a",
            "project_id": project_id,
        })
        self.assertEqual(evidence["count"], 1)
        self.assertEqual(evidence["evidence"][0]["kind"], "build")


if __name__ == "__main__":
    unittest.main(verbosity=2)
