import json
import secrets
import threading
import unittest
from http.server import BaseHTTPRequestHandler
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from relay import Relay, ThreadingHTTPServer, make_handler


class MCPTransportTests(unittest.TestCase):
    def test_loopback_bind_skips_reverse_dns(self):
        with patch("socket.getfqdn", side_effect=AssertionError("reverse DNS must not run")):
            server = ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
        try:
            self.assertEqual(server.server_name, "127.0.0.1")
            self.assertGreater(server.server_port, 0)
        finally:
            server.server_close()

    def setUp(self):
        self.agent_tokens = {"device-a": secrets.token_hex(32)}
        self.client_token = secrets.token_hex(32)
        handler = make_handler(
            Relay(self.agent_tokens),
            self.agent_tokens,
            self.client_token,
        )
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        self.url = self.base + "/mcp"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)

    def post(self, payload, headers=None, token=None):
        merged = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "Authorization": "Bearer " + (token or self.client_token),
        }
        if headers:
            merged.update(headers)
        request = Request(
            self.url,
            data=json.dumps(payload).encode("utf-8"),
            headers=merged,
            method="POST",
        )
        try:
            response = urlopen(request, timeout=5)
        except HTTPError as error:
            raw = error.read()
            return error.code, error.headers, (
                json.loads(raw.decode("utf-8")) if raw else None
            )
        with response:
            raw = response.read()
            return response.status, response.headers, (
                json.loads(raw.decode("utf-8")) if raw else None
            )

    def modern_meta(self):
        return {
            "io.modelcontextprotocol/protocolVersion": "2026-07-28",
            "io.modelcontextprotocol/clientInfo": {
                "name": "Chengxu MCP Transport Test",
                "version": "1.0.0",
            },
            "io.modelcontextprotocol/clientCapabilities": {},
        }

    def modern_headers(self, method, name=None):
        result = {
            "MCP-Protocol-Version": "2026-07-28",
            "Mcp-Method": method,
        }
        if name:
            result["Mcp-Name"] = name
        return result

    def test_01_legacy_initialize_and_notifications(self):
        status, headers, response = self.post({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "legacy-test", "version": "1.0"},
            },
        })
        self.assertEqual(status, 200)
        self.assertEqual(response["result"]["protocolVersion"], "2025-03-26")
        self.assertEqual(response["result"]["serverInfo"]["version"], "0.6.0")
        self.assertIn("application/json", headers.get("Content-Type", ""))

        status, _, response = self.post({
            "jsonrpc": "2.0",
            "method": "notifications/initialized",
            "params": {},
        })
        self.assertEqual(status, 202)
        self.assertIsNone(response)

        status, _, response = self.post({
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/list",
            "params": {},
        })
        self.assertEqual(status, 200)
        self.assertEqual(len(response["result"]["tools"]), 22)

    def test_02_modern_discovery(self):
        status, _, response = self.post(
            {
                "jsonrpc": "2.0",
                "id": "discover-1",
                "method": "server/discover",
                "params": {"_meta": self.modern_meta()},
            },
            self.modern_headers("server/discover"),
        )
        self.assertEqual(status, 200)
        result = response["result"]
        self.assertEqual(result["resultType"], "complete")
        self.assertIn("2026-07-28", result["supportedVersions"])
        self.assertEqual(result["_meta"]["io.modelcontextprotocol/serverInfo"]["version"], "0.6.0")
        self.assertEqual(result["cacheScope"], "private")

    def test_03_modern_tools_list_and_call(self):
        status, _, listed = self.post(
            {
                "jsonrpc": "2.0",
                "id": 10,
                "method": "tools/list",
                "params": {"_meta": self.modern_meta()},
            },
            self.modern_headers("tools/list"),
        )
        self.assertEqual(status, 200)
        self.assertEqual(len(listed["result"]["tools"]), 22)
        self.assertEqual(listed["result"]["cacheScope"], "private")

        status, _, called = self.post(
            {
                "jsonrpc": "2.0",
                "id": 11,
                "method": "tools/call",
                "params": {
                    "name": "list_devices",
                    "arguments": {},
                    "_meta": self.modern_meta(),
                },
            },
            self.modern_headers("tools/call", "list_devices"),
        )
        self.assertEqual(status, 200)
        self.assertFalse(called["result"]["isError"])
        self.assertIn("structuredContent", called["result"])
        self.assertEqual(called["result"]["structuredContent"]["devices"][0]["device_id"], "device-a")

    def test_04_rejects_header_mismatch(self):
        payload = {
            "jsonrpc": "2.0",
            "id": 12,
            "method": "tools/list",
            "params": {"_meta": self.modern_meta()},
        }
        status, _, body = self.post(payload, self.modern_headers("tools/call"))
        self.assertEqual(status, 400)
        self.assertEqual(body["error"]["code"], -32020)

    def test_05_content_accept_origin_and_auth(self):
        payload = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
        self.assertEqual(self.post(payload, {"Content-Type": "text/plain"})[0], 415)
        self.assertEqual(self.post(payload, {"Accept": "application/json"})[0], 406)
        self.assertEqual(self.post(payload, {"Origin": "https://evil.example"})[0], 403)
        self.assertEqual(self.post(payload, token="invalid")[0], 401)

    def test_06_get_and_delete_not_supported_without_sessions(self):
        for method in ("GET", "DELETE"):
            request = Request(
                self.url,
                headers={"Authorization": "Bearer " + self.client_token},
                method=method,
            )
            with self.assertRaises(HTTPError) as error:
                urlopen(request, timeout=5)
            self.assertEqual(error.exception.code, 405)
            self.assertEqual(error.exception.headers.get("Allow"), "POST")

    def test_07_invalid_json_rpc(self):
        status, _, response = self.post({"jsonrpc": "1.0", "id": 1, "method": "tools/list"})
        self.assertEqual(status, 400)
        self.assertEqual(response["error"]["code"], -32600)

        status, _, response = self.post({
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "missing_tool", "arguments": {}},
        })
        self.assertEqual(status, 200)
        self.assertEqual(response["error"]["code"], -32602)


    def test_08_unsupported_modern_protocol_version(self):
        meta = self.modern_meta()
        meta["io.modelcontextprotocol/protocolVersion"] = "2026-07-27"
        status, _, body = self.post(
            {
                "jsonrpc": "2.0",
                "id": 20,
                "method": "tools/list",
                "params": {"_meta": meta},
            },
            {
                "MCP-Protocol-Version": "2026-07-27",
                "Mcp-Method": "tools/list",
            },
        )
        self.assertEqual(status, 400)
        self.assertEqual(body["error"]["code"], -32022)
        self.assertIn("2026-07-28", body["error"]["data"]["supported"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
