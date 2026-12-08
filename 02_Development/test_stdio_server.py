import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent import Agent
from stdio_server import _server_instructions, handle_message, tool_catalog


class StdioMCPTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "hello.txt").write_text("?? stdio MCP", encoding="utf-8")
        self.agent = Agent(self.root, approval_callback=lambda prompt: True, state_dir=self.root / "state")

    def tearDown(self):
        self.agent.close()
        self.temp.cleanup()

    def request(self, method, params=None, message_id=1):
        return handle_message({
            "jsonrpc": "2.0",
            "id": message_id,
            "method": method,
            "params": params or {},
        }, self.agent)

    def test_01_discovery_and_legacy_initialize(self):
        discovered = self.request(
            "server/discover",
            {"_meta": {
                "io.modelcontextprotocol/protocolVersion": "2026-07-28",
                "io.modelcontextprotocol/clientInfo": {"name": "test", "version": "1"},
                "io.modelcontextprotocol/clientCapabilities": {},
            }},
        )
        self.assertEqual(discovered["result"]["resultType"], "complete")
        self.assertIn("2026-07-28", discovered["result"]["supportedVersions"])

        initialized = self.request(
            "initialize",
            {"protocolVersion": "2025-03-26", "capabilities": {},
             "clientInfo": {"name": "legacy", "version": "1"}},
        )
        self.assertEqual(initialized["result"]["protocolVersion"], "2025-03-26")
        self.assertEqual(initialized["result"]["serverInfo"]["version"], "0.6.0")

    def test_01b_instructions_match_local_platform(self):
        with patch("stdio_server.sys.platform", "darwin"):
            mac_instructions = _server_instructions()
        self.assertIn("Local macOS MCP server", mac_instructions)
        self.assertIn("macOS approval dialog", mac_instructions)

        with patch("stdio_server.sys.platform", "win32"):
            windows_instructions = _server_instructions()
        self.assertIn("Local Windows MCP server", windows_instructions)
        self.assertIn("Windows approval dialog", windows_instructions)

    def test_02_tool_catalog_is_local_and_device_free(self):
        catalog = tool_catalog()
        self.assertEqual(len(catalog), 22)
        for tool in catalog:
            self.assertNotIn("device_id", tool["inputSchema"]["properties"])
            self.assertNotIn("device_id", tool["inputSchema"].get("required", []))
        self.assertTrue(catalog[0]["annotations"]["readOnlyHint"])

    def test_03_list_devices_and_local_file_read(self):
        devices = self.request("tools/call", {
            "name": "list_devices", "arguments": {}
        })
        self.assertFalse(devices["result"]["isError"])
        parsed = json.loads(devices["result"]["content"][0]["text"])
        self.assertTrue(parsed["devices"][0]["online"])
        self.assertEqual(Path(parsed["devices"][0]["workspace"]).resolve(), self.root.resolve())

        read = self.request("tools/call", {
            "name": "read_file", "arguments": {"path": "hello.txt"}
        })
        parsed = json.loads(read["result"]["content"][0]["text"])
        self.assertEqual(parsed["text"], "?? stdio MCP")

    def test_04_workspace_write_and_path_boundary(self):
        written = self.request("tools/call", {
            "name": "write_file",
            "arguments": {"path": "created.txt", "content": "local write"},
        })
        self.assertFalse(written["result"]["isError"])
        self.assertEqual((self.root / "created.txt").read_text(), "local write")

        escaped = self.request("tools/call", {
            "name": "read_file", "arguments": {"path": "../outside.txt"}
        })
        self.assertTrue(escaped["result"]["isError"])

    def test_05_approval_callback_is_used_for_command(self):
        prompts = []
        agent = Agent(self.root, approval_callback=lambda prompt: prompts.append(prompt) or True)
        try:
            result = agent.execute(
                "run_command",
                {"command": f'"{sys.executable}" -c "print(12345)"', "timeout_seconds": 10},
            )
            self.assertTrue(result["ok"], result)
            self.assertIn("12345", result["output"])
            self.assertEqual(len(prompts), 1)
            self.assertIn("print(12345)", prompts[0])
        finally:
            agent.close()

    def test_06_notification_has_no_response(self):
        result = handle_message({
            "jsonrpc": "2.0",
            "method": "notifications/initialized",
            "params": {},
        }, self.agent)
        self.assertIsNone(result)

    def test_07_stdio_process_end_to_end(self):
        server_path = Path(__file__).with_name("stdio_server.py")
        requests = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                        "clientInfo": {"name": "subprocess-test", "version": "1"}}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
             "params": {"name": "read_file", "arguments": {"path": "hello.txt"}}},
        ]
        completed = subprocess.run(
            [sys.executable, str(server_path), "--root", str(self.root), "--no-approval-dialog"],
            input="".join(json.dumps(item, ensure_ascii=False) + "\n" for item in requests),
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stderr, "")
        responses = [json.loads(line) for line in completed.stdout.splitlines()]
        self.assertEqual(len(responses), 3)
        self.assertEqual(len(responses[1]["result"]["tools"]), 22)
        read_result = json.loads(responses[2]["result"]["content"][0]["text"])
        self.assertEqual(read_result["text"], "?? stdio MCP")


    def test_09_project_registry_tools_roundtrip(self):
        project = self.root / "project"
        project.mkdir()
        (project / "PROJECT_HANDOFF.md").write_text(
            "# Test handoff\n", encoding="utf-8"
        )

        registered = self.request("tools/call", {
            "name": "register_project",
            "arguments": {
                "path": "project",
                "name": "Registry Demo",
                "project_type": "embedded",
                "chip_model": "TS8001",
                "handoff_relpath": "PROJECT_HANDOFF.md",
            },
        })
        self.assertFalse(registered["result"]["isError"])
        project_data = json.loads(
            registered["result"]["content"][0]["text"]
        )
        project_id = project_data["project"]["id"]

        listed = self.request("tools/call", {
            "name": "list_projects",
            "arguments": {},
        })
        listed_data = json.loads(listed["result"]["content"][0]["text"])
        self.assertEqual(listed_data["count"], 1)

        inspected = self.request("tools/call", {
            "name": "inspect_project",
            "arguments": {"project_id": project_id},
        })
        inspected_data = json.loads(
            inspected["result"]["content"][0]["text"]
        )
        self.assertTrue(inspected_data["handoff_exists"])

        updated = self.request("tools/call", {
            "name": "update_project",
            "arguments": {"project_id": project_id, "sdk_version": "1.6.4"},
        })
        updated_data = json.loads(updated["result"]["content"][0]["text"])
        self.assertEqual(updated_data["project"]["sdk_version"], "1.6.4")

        artifact = project / "firmware.hex"
        artifact.write_text(":00000001FF\\n", encoding="ascii")
        recorded = self.request("tools/call", {
            "name": "record_evidence",
            "arguments": {
                "project_id": project_id,
                "kind": "build",
                "result": "success",
                "summary": "STDIO evidence round-trip",
                "artifact_path": "firmware.hex",
            },
        })
        recorded_data = json.loads(recorded["result"]["content"][0]["text"])
        self.assertTrue(recorded_data["ok"])
        self.assertEqual(len(recorded_data["evidence"]["sha256"]), 64)

        evidence_list = self.request("tools/call", {
            "name": "list_evidence",
            "arguments": {"project_id": project_id},
        })
        evidence_data = json.loads(evidence_list["result"]["content"][0]["text"])
        self.assertEqual(evidence_data["count"], 1)
        self.assertEqual(evidence_data["evidence"][0]["kind"], "build")

        archived = self.request("tools/call", {
            "name": "archive_project",
            "arguments": {"project_id": project_id},
        })
        archived_data = json.loads(archived["result"]["content"][0]["text"])
        self.assertEqual(archived_data["project"]["status"], "archived")

    def test_08_unsupported_modern_version_is_rejected(self):
        response = self.request(
            "tools/list",
            {"_meta": {
                "io.modelcontextprotocol/protocolVersion": "2026-07-27",
                "io.modelcontextprotocol/clientInfo": {"name": "test", "version": "1"},
                "io.modelcontextprotocol/clientCapabilities": {},
            }},
        )
        self.assertEqual(response["error"]["code"], -32022)
        self.assertIn("2026-07-28", response["error"]["data"]["supported"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
