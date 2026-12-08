
import concurrent.futures as cf
import json
import os
import secrets
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from urllib.error import HTTPError

from relay import Relay, make_handler, ThreadingHTTPServer, TOOLS, validate_tool_arguments
from client import rpc
from agent import Agent, post
from unittest.mock import patch


class Integration(unittest.TestCase):
    def setUp(self):
        self.tokens = {
            device: secrets.token_hex(32)
            for device in ("device-a", "device-b")
        }
        self.ct = secrets.token_hex(32)
        self.relay = Relay(self.tokens)
        handler = make_handler(self.relay, self.tokens, self.ct)
        handler.log_message = lambda *args: None
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.thread = threading.Thread(
            target=self.server.serve_forever,
            daemon=True,
        )
        self.thread.start()
        self.base = "http://127.0.0.1:" + str(self.server.server_port)
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.procs = []

        for device in self.tokens:
            folder = self.root / device
            folder.mkdir()
            (folder / "hello.txt").write_text(device, encoding="utf-8")
        (self.root / "secret.txt").write_text("secret")

    def tearDown(self):
        for process in self.procs:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.tmp.cleanup()

    def call(self, name, device="device-a", **args):
        if name != "list_devices":
            args["device_id"] = device
        result = rpc(
            self.base,
            self.ct,
            "tools/call",
            {"name": name, "arguments": args},
        )["result"]
        return json.loads(result["content"][0]["text"])

    def start(self, device="device-a", **kwargs):
        options = {
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
        }
        options.update(kwargs)
        process = subprocess.Popen(
            [
                sys.executable,
                str(Path(__file__).with_name("agent.py")),
                "--root",
                str(self.root / device),
                "--device",
                device,
                "--server",
                self.base,
                "--log",
                str(self.root / (device + ".log")),
                "--deny-approvals",
            ],
            env={**os.environ, "DC_AGENT_TOKEN": self.tokens[device]},
            **options,
        )
        self.procs.append(process)
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            if self.call("device_status", device)["online"]:
                return process
            time.sleep(0.05)
        self.fail("Agent failed to connect")

    def send(self, device, route, session, **payload):
        return post(
            self.base,
            self.tokens[device],
            "/agent/" + route,
            {"device_id": device, "session": session, **payload},
        )

    def call_agent_tool(self, agent, session, name, **args):
        self.send("device-a", "heartbeat", session)
        with cf.ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(self.call, name, **args)
            job = self.send("device-a", "poll", session)["job"]
            self.assertIsNotNone(job)
            self.assertEqual(job["name"], name)
            with patch("agent.approve", return_value=True):
                result = agent.execute(job["name"], job["args"])
            accepted = self.send(
                "device-a",
                "result",
                session,
                id=job["id"],
                result=result,
            )
            self.assertTrue(accepted["accepted"])
            return future.result(timeout=10)

    def test_01_protocol_auth_offline(self):
        self.assertFalse(self.call("device_status")["online"])
        self.assertFalse(self.call("list_directory")["ok"])
        self.assertEqual(len(self.call("list_devices")["devices"]), 2)

        for token in ("bad", self.tokens["device-a"]):
            for _ in range(5):
                with self.assertRaises(HTTPError) as error:
                    rpc(self.base, token, "tools/list")
                self.assertEqual(error.exception.code, 401)

        initialized = rpc(
            self.base,
            self.ct,
            "initialize",
        )["result"]
        self.assertEqual(initialized["serverInfo"]["version"], "0.6.0")
        self.assertEqual(len(rpc(self.base, self.ct, "tools/list")["result"]["tools"]), 22)

        for args in (
            {},
            {"device_id": "device-a", "path": "hello.txt", "offset": True},
            {"device_id": "device-a", "path": "hello.txt", "offset": -1},
        ):
            self.assertIn(
                "error",
                rpc(
                    self.base,
                    self.ct,
                    "tools/call",
                    {"name": "read_file", "arguments": args},
                ),
            )
        self.assertFalse(self.call("device_status", "unknown")["ok"])

    def test_02_paths_and_restricted_task(self):
        self.start()
        self.assertTrue(self.call("list_directory")["ok"])
        self.assertEqual(self.call("read_file", path="hello.txt")["text"], "device-a")

        for path in ("../secret.txt", str(self.root / "secret.txt")):
            self.assertFalse(self.call("read_file", path=path)["ok"])

        if os.name != "nt":
            (self.root / "device-a" / "escape").symlink_to(self.root / "secret.txt")
            self.assertFalse(self.call("read_file", path="escape")["ok"])

        self.assertFalse(self.call("run_task", task="python_version")["ok"])
        invalid = rpc(
            self.base,
            self.ct,
            "tools/call",
            {
                "name": "run_task",
                "arguments": {"device_id": "device-a", "task": "cmd.exe"},
            },
        )
        self.assertIn("error", invalid)
        self.assertTrue((self.root / "device-a.log").exists())

    def test_03_utf8_pagination(self):
        self.start()
        for prefix in (16381, 16382, 16383, 16384):
            original = "a" * prefix + "🙂中文" * 10000
            (self.root / "device-a" / "unicode.txt").write_text(
                original,
                encoding="utf-8",
            )
            chunks = []
            offset = 0
            while True:
                result = self.call("read_file", path="unicode.txt", offset=offset)
                self.assertTrue(result["ok"], result)
                chunks.append(result["text"])
                if not result["truncated"]:
                    self.assertIsNone(result["next_offset"])
                    break
                self.assertGreater(result["next_offset"], offset)
                offset = result["next_offset"]
            self.assertEqual("".join(chunks), original)

        self.assertFalse(
            self.call("read_file", path="unicode.txt", offset=16385)["ok"]
        )
        (self.root / "device-a" / "bad.txt").write_bytes(b"\xff")
        self.assertFalse(self.call("read_file", path="bad.txt")["ok"])
        self.assertFalse(
            self.call("read_file", path="hello.txt", offset=999)["ok"]
        )

    def test_04_two_devices_concurrency(self):
        self.start()
        self.start("device-b")
        with cf.ThreadPoolExecutor(max_workers=8) as pool:
            def check(index):
                device = "device-a" if index % 2 == 0 else "device-b"
                started = time.monotonic()
                result = self.call("read_file", device, path="hello.txt")
                self.assertEqual(result["text"], device)
                return (time.monotonic() - started) * 1000

            samples = list(pool.map(check, range(100)))
        print(
            f"  100 requests: mean={sum(samples) / len(samples):.2f}ms "
            f"max={max(samples):.2f}ms, routing errors=0",
            flush=True,
        )

    def test_05_device_identity_and_session(self):
        session_a = "a" * 32
        session_b = "b" * 32
        self.send("device-a", "register", session_a)
        self.send("device-b", "register", session_b)

        with self.assertRaises(HTTPError) as error:
            post(
                self.base,
                self.tokens["device-a"],
                "/agent/register",
                {"device_id": "device-b", "session": session_a},
            )
        self.assertEqual(error.exception.code, 403)

        with self.assertRaises(HTTPError) as error:
            self.send("device-a", "register", "c" * 32)
        self.assertEqual(error.exception.code, 409)

        with cf.ThreadPoolExecutor() as pool:
            future = pool.submit(self.call, "read_file", path="hello.txt")
            job = self.send("device-a", "poll", session_a)["job"]
            self.assertFalse(
                self.send(
                    "device-b",
                    "result",
                    session_b,
                    id=job["id"],
                    result={"ok": True, "text": "forged"},
                )["accepted"]
            )
            self.assertTrue(
                self.send(
                    "device-a",
                    "result",
                    session_a,
                    id=job["id"],
                    result={"ok": True, "text": "correct"},
                )["accepted"]
            )
            self.assertEqual(future.result(timeout=5)["text"], "correct")
            self.assertFalse(
                self.send(
                    "device-a",
                    "result",
                    session_a,
                    id=job["id"],
                    result={"ok": True},
                )["accepted"]
            )

        self.send("device-a", "disconnect", session_a)
        self.send("device-a", "register", "c" * 32)
        with self.assertRaises(HTTPError) as error:
            self.send("device-a", "heartbeat", session_a)
        self.assertEqual(error.exception.code, 409)

    @unittest.skipIf(
        os.name == "nt",
        "POSIX SIGINT subprocess test; Windows Ctrl+C requires manual verification",
    )
    def test_06_graceful_disconnect(self):
        process = self.start()
        started = time.monotonic()
        process.send_signal(__import__("signal").SIGINT)
        process.wait(timeout=15)
        self.assertFalse(self.call("device_status")["online"])
        print(
            f"  graceful agent stop + status: "
            f"{(time.monotonic() - started) * 1000:.2f}ms",
            flush=True,
        )

    def test_07_abrupt_disconnect_restart(self):
        process = self.start()
        started = time.monotonic()
        process.kill()
        process.wait(timeout=5)

        while self.call("device_status")["online"] and time.monotonic() - started < 6:
            time.sleep(0.05)

        elapsed = time.monotonic() - started
        self.assertFalse(self.call("device_status")["online"])
        self.assertLess(elapsed, 6)
        print(f"  abrupt disconnect detected in {elapsed:.3f}s", flush=True)
        self.assertFalse(self.call("read_file", path="hello.txt")["ok"])
        self.start()
        self.assertEqual(
            self.call("read_file", path="hello.txt")["text"],
            "device-a",
        )

    def test_08_inflight_disconnect_no_replay(self):
        session = "a" * 32
        self.send("device-a", "register", session)
        with cf.ThreadPoolExecutor() as pool:
            future = pool.submit(self.call, "read_file", path="hello.txt")
            job = self.send("device-a", "poll", session)["job"]
            self.send("device-a", "disconnect", session)
            result = future.result(timeout=5)
            self.assertFalse(result["ok"])
            self.assertTrue(result["execution_uncertain"])

        new_session = "c" * 32
        self.send("device-a", "register", new_session)
        self.assertFalse(
            self.send(
                "device-a",
                "result",
                new_session,
                id=job["id"],
                result={"ok": True},
            )["accepted"]
        )
        self.assertIsNone(self.send("device-a", "poll", new_session)["job"])

    @unittest.skipIf(os.name == "nt" or sys.platform == "darwin" or os.environ.get("CI") == "true", "interactive PTY approval test; macOS uses native AppleScript dialog")
    def test_09_approval_heartbeat(self):
        import pty
        import select

        master, slave = pty.openpty()
        try:
            self.start(stdin=slave, stdout=slave, stderr=slave)
            os.close(slave)
            slave = None
            with cf.ThreadPoolExecutor() as pool:
                future = pool.submit(
                    self.call,
                    "run_task",
                    task="python_version",
                )
                output = b""
                deadline = time.monotonic() + 5
                while b"Approve" not in output and time.monotonic() < deadline:
                    if select.select([master], [], [], 0.2)[0]:
                        output += os.read(master, 4096)
                self.assertIn(b"Approve", output)
                time.sleep(6)
                self.assertTrue(self.call("device_status")["online"])
                os.write(master, b"y\n")
                self.assertTrue(future.result(timeout=5)["ok"])
        finally:
            if slave is not None:
                os.close(slave)
            os.close(master)

    def test_10_write_file_create_rewrite_append(self):
        self.start()

        created = self.call(
            "write_file",
            path="note.txt",
            content="承序写入验证",
        )
        self.assertTrue(created["ok"], created)
        self.assertEqual(created["bytes_written"], 18)
        self.assertEqual(
            self.call("read_file", path="note.txt")["text"],
            "承序写入验证",
        )

        rewritten = self.call(
            "write_file",
            path="note.txt",
            content="replaced",
            mode="rewrite",
        )
        self.assertTrue(rewritten["ok"], rewritten)
        self.assertEqual(
            self.call("read_file", path="note.txt")["text"],
            "replaced",
        )

        appended = self.call(
            "write_file",
            path="note.txt",
            content="+tail",
            mode="append",
        )
        self.assertTrue(appended["ok"], appended)
        self.assertEqual(
            self.call("read_file", path="note.txt")["text"],
            "replaced+tail",
        )

        self.assertFalse(
            self.call(
                "write_file",
                path="../secret.txt",
                content="not allowed",
            )["ok"]
        )
        self.assertFalse(
            self.call(
                "write_file",
                path="missing-folder/new.txt",
                content="parent missing",
            )["ok"]
        )

    def test_11_create_directory_and_search_files(self):
        self.start()

        created = self.call(
            "create_directory",
            path="src/nested",
        )
        self.assertTrue(created["ok"], created)
        self.assertTrue(created["created"])

        repeated = self.call(
            "create_directory",
            path="src/nested",
        )
        self.assertTrue(repeated["ok"], repeated)
        self.assertFalse(repeated["created"])

        written = self.call(
            "write_file",
            path="src/nested/main.c",
            content='const char *tag = "ChengxuMarker";\\n',
        )
        self.assertTrue(written["ok"], written)

        found = self.call(
            "search_files",
            query="chengxumarker",
            path="src",
            file_pattern="*.c",
        )
        self.assertTrue(found["ok"], found)
        self.assertEqual(found["match_count"], 1)
        self.assertEqual(found["matches"][0]["path"], "src/nested/main.c")
        self.assertEqual(found["matches"][0]["line"], 1)

        missing = self.call(
            "search_files",
            query="not-present",
            path="src",
        )
        self.assertTrue(missing["ok"], missing)
        self.assertEqual(missing["match_count"], 0)

        outside = self.call(
            "search_files",
            query="anything",
            path="../",
        )
        self.assertFalse(outside["ok"])

    def test_12_run_command_requires_local_approval(self):
        self.start()
        result = self.call(
            "run_command",
            command=f'"{sys.executable}" -c "print(\'SHOULD_NOT_RUN\')"',
            timeout_seconds=5,
        )
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "Operator did not approve")

    def test_13_run_command_executes_after_approval_and_times_out(self):
        agent = Agent(self.root / "device-a", state_dir=self.root / "state-device-a")
        command = f'"{sys.executable}" -c "print(\'CHENGXU_COMMAND_OK\')"'
        with patch("agent.approve", return_value=True):
            result = agent.execute(
                "run_command",
                {"command": command, "timeout_seconds": 10},
            )
        self.assertTrue(result["ok"], result)
        self.assertIn("CHENGXU_COMMAND_OK", result["output"])

        slow_command = f'"{sys.executable}" -c "import time; time.sleep(3)"'
        with patch("agent.approve", return_value=True):
            timeout_result = agent.execute(
                "run_command",
                {"command": slow_command, "timeout_seconds": 1},
            )
        self.assertFalse(timeout_result["ok"])
        self.assertTrue(timeout_result["timed_out"])
        agent.close()


    def test_14_background_task_tool_contract(self):
        schemas = {tool["name"]: tool["inputSchema"] for tool in TOOLS}
        expected = {
            "start_background_task",
            "list_tasks",
            "get_task_status",
            "read_task_logs",
            "stop_task",
            "record_evidence",
            "list_evidence",
        }
        self.assertTrue(expected.issubset(schemas))

        self.assertTrue(
            validate_tool_arguments(
                "start_background_task",
                {
                    "device_id": "device-a",
                    "command": "py -3 -m unittest",
                    "cwd": "src",
                },
                schemas["start_background_task"],
            )
        )
        self.assertFalse(
            validate_tool_arguments(
                "start_background_task",
                {
                    "device_id": "device-a",
                    "command": "",
                },
                schemas["start_background_task"],
            )
        )
        self.assertTrue(
            validate_tool_arguments(
                "read_task_logs",
                {
                    "device_id": "device-a",
                    "task_id": "a" * 32,
                    "stream": "both",
                    "offset": 0,
                    "max_bytes": 4096,
                    "tail": True,
                },
                schemas["read_task_logs"],
            )
        )
        self.assertFalse(
            validate_tool_arguments(
                "read_task_logs",
                {
                    "device_id": "device-a",
                    "task_id": "a" * 32,
                    "stream": "combined",
                },
                schemas["read_task_logs"],
            )
        )

        self.assertTrue(
            validate_tool_arguments(
                "record_evidence",
                {
                    "device_id": "device-a",
                    "project_id": "b" * 32,
                    "kind": "build",
                    "result": "success",
                    "summary": "build passed",
                    "artifact_path": "out/firmware.hex",
                },
                schemas["record_evidence"],
            )
        )

    def test_15_client_cli_exposes_background_task_commands(self):
        client_path = Path(__file__).with_name("client.py")
        completed = subprocess.run(
            [sys.executable, str(client_path), "--help"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        for name in (
            "start_background_task",
            "list_tasks",
            "get_task_status",
            "read_task_logs",
            "stop_task",
        ):
            self.assertIn(name, completed.stdout)

    def test_16_background_task_mcp_roundtrip(self):
        session = "d" * 32
        self.assertTrue(self.send("device-a", "register", session)["ok"])
        agent = Agent(self.root / "device-a", state_dir=self.root / "state-device-a")
        try:
            quick_script = self.root / "device-a" / "mcp_quick.py"
            quick_script.write_text(
                "import sys, time\n"
                "print('MCP_TASK_BEGIN', flush=True)\n"
                "print('MCP_TASK_STDERR', file=sys.stderr, flush=True)\n"
                "time.sleep(0.3)\n"
                "print('MCP_TASK_DONE', flush=True)\n",
                encoding="utf-8",
            )
            command = subprocess.list2cmdline(
                [sys.executable, "-u", str(quick_script)]
            )
            started = self.call_agent_tool(
                agent,
                session,
                "start_background_task",
                command=command,
                cwd=".",
            )
            self.assertTrue(started["ok"], started)
            task_id = started["task_id"]
            self.assertGreater(started["pid"], 0)

            deadline = time.monotonic() + 10
            status = self.call_agent_tool(
                agent, session, "get_task_status", task_id=task_id
            )
            while status["status"] not in ("completed", "failed", "stopped") and time.monotonic() < deadline:
                time.sleep(0.05)
                status = self.call_agent_tool(
                    agent, session, "get_task_status", task_id=task_id
                )
            self.assertEqual(status["status"], "completed")
            self.assertEqual(status["exit_code"], 0)

            logs = self.call_agent_tool(
                agent,
                session,
                "read_task_logs",
                task_id=task_id,
                stream="both",
                tail=True,
                max_bytes=4096,
            )
            self.assertIn("MCP_TASK_DONE", logs["streams"]["stdout"]["text"])
            self.assertIn("MCP_TASK_STDERR", logs["streams"]["stderr"]["text"])

            long_script = self.root / "device-a" / "mcp_long.py"
            long_script.write_text(
                "import time\n"
                "print('MCP_TASK_RUNNING', flush=True)\n"
                "time.sleep(60)\n",
                encoding="utf-8",
            )
            long_command = subprocess.list2cmdline(
                [sys.executable, "-u", str(long_script)]
            )
            long_started = self.call_agent_tool(
                agent,
                session,
                "start_background_task",
                command=long_command,
            )
            self.assertTrue(long_started["ok"], long_started)
            stopped = self.call_agent_tool(
                agent,
                session,
                "stop_task",
                task_id=long_started["task_id"],
            )
            self.assertTrue(stopped["ok"], stopped)
            self.assertTrue(stopped["stopped"], stopped)

            listed = self.call_agent_tool(
                agent, session, "list_tasks"
            )
            self.assertEqual(len(listed["tasks"]), 2)
        finally:
            agent.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)

