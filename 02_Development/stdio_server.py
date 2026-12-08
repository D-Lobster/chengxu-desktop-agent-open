"""Local stdio MCP server for Chengxu Desktop Agent.

The server is launched by an MCP host as a child process. It writes protocol
messages only to stdout; diagnostics and approval UI remain local to the host operating system.
"""
import argparse
import copy
import json
import os
import sys

from agent import Agent
from relay import TOOLS, validate_tool_arguments

CURRENT_VERSION = "2026-07-28"
LEGACY_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")
DEVICE_ID = "macos-local" if sys.platform == "darwin" else "windows-local"
MAX_LINE_BYTES = 262144


def tool_catalog():
    catalog = copy.deepcopy(TOOLS)
    for tool in catalog:
        schema = tool["inputSchema"]
        properties = schema.get("properties", {})
        properties.pop("device_id", None)
        schema["required"] = [
            key for key in schema.get("required", []) if key != "device_id"
        ]
        if not schema["required"]:
            schema.pop("required", None)

        name = tool["name"]
        if name in {
            "list_devices", "device_status", "list_directory", "read_file",
            "search_files", "list_tasks", "get_task_status", "read_task_logs",
            "list_projects", "get_project", "inspect_project", "list_evidence",
        }:
            tool["annotations"] = {
                "readOnlyHint": True,
                "destructiveHint": False,
                "openWorldHint": False,
            }
        elif name in {
            "write_file", "create_directory", "register_project",
            "update_project", "archive_project", "record_evidence",
        }:
            tool["annotations"] = {
                "readOnlyHint": False,
                "destructiveHint": name == "write_file",
                "openWorldHint": False,
            }
        else:
            tool["annotations"] = {
                "readOnlyHint": False,
                "destructiveHint": True,
                "openWorldHint": True,
            }
    return catalog


TOOLS_LOCAL = tool_catalog()


def _meta(params):
    value = params.get("_meta", {})
    return value if isinstance(value, dict) else {}


def _modern(params):
    return _meta(params).get(
        "io.modelcontextprotocol/protocolVersion"
    ) == CURRENT_VERSION


def _error(message_id, code, message):
    return {
        "jsonrpc": "2.0",
        "id": message_id,
        "error": {"code": code, "message": message},
    }


def _result(message_id, result):
    return {"jsonrpc": "2.0", "id": message_id, "result": result}


def handle_message(payload, agent):
    if not isinstance(payload, dict):
        return _error(None, -32600, "Invalid Request")

    message_id = payload.get("id")
    method = payload.get("method")
    params = payload.get("params", {})
    if (
        payload.get("jsonrpc") != "2.0"
        or not isinstance(method, str)
        or not method
        or ("id" in payload and (
            message_id is None
            or isinstance(message_id, bool)
            or not isinstance(message_id, (str, int, float))
        ))
        or not isinstance(params, dict)
    ):
        return _error(message_id, -32600, "Invalid Request")

    if "id" not in payload:
        if method.startswith("notifications/"):
            return None
        return _error(None, -32600, "Request id is required")

    request_meta = _meta(params)
    requested_version = request_meta.get(
        "io.modelcontextprotocol/protocolVersion"
    )
    supported_versions = [CURRENT_VERSION, *LEGACY_VERSIONS]
    if requested_version and requested_version not in supported_versions:
        return {
            "jsonrpc": "2.0",
            "id": message_id,
            "error": {
                "code": -32022,
                "message": "Unsupported protocol version",
                "data": {
                    "supported": supported_versions,
                    "requested": requested_version,
                },
            },
        }
    modern = _modern(params)
    if modern and (
        not isinstance(request_meta.get("io.modelcontextprotocol/clientInfo"), dict)
        or not isinstance(request_meta.get("io.modelcontextprotocol/clientCapabilities"), dict)
    ):
        return _error(
            message_id,
            -32602,
            "Modern MCP requests require clientInfo and clientCapabilities in _meta",
        )
    if method == "server/discover":
        return _result(message_id, {
            "resultType": "complete",
            "supportedVersions": [CURRENT_VERSION, *LEGACY_VERSIONS],
            "capabilities": {"tools": {"listChanged": False}},
            "_meta": {
                "io.modelcontextprotocol/serverInfo": {
                    "name": "Chengxu Desktop Agent",
                    "version": "0.6.0",
                }
            },
            "instructions": (
                "This server controls the local Windows computer. File operations "
                "are restricted to the configured Workspace. Shell commands and "
                "background task creation require a local Windows confirmation dialog. "
                "The Workspace is not an operating-system sandbox."
            ),
            "ttlMs": 60000,
            "cacheScope": "private",
        })

    if method == "initialize":
        requested = params.get("protocolVersion", "2025-03-26")
        if requested not in LEGACY_VERSIONS:
            requested = "2025-11-25"
        return _result(message_id, {
            "protocolVersion": requested,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {
                "name": "Chengxu Desktop Agent",
                "version": "0.6.0",
            },
            "instructions": (
                "Local Windows MCP server. Workspace file tools are root-restricted; "
                "shell and background task creation require the local three-choice approval dialog."
            ),
        })

    if method == "ping":
        return _result(message_id, {})

    if method == "tools/list":
        listing = {"tools": TOOLS_LOCAL}
        if modern:
            listing.update({"ttlMs": 60000, "cacheScope": "private"})
        return _result(message_id, listing)

    if method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments", {})
        schema = next(
            (item["inputSchema"] for item in TOOLS_LOCAL if item["name"] == name),
            None,
        )
        if not schema or not validate_tool_arguments(name, arguments, schema):
            return _error(message_id, -32602, "Invalid tool or arguments")

        if name == "list_devices":
            data = {
                "ok": True,
                "devices": [{
                    "device_id": DEVICE_ID,
                    "online": True,
                    "workspace": str(agent.root),
                }],
            }
        elif name == "device_status":
            data = {
                "ok": True,
                "device_id": DEVICE_ID,
                "online": True,
                "workspace": str(agent.root),
            }
        else:
            data = agent.execute(name, arguments)

        tool_result = {
            "content": [{
                "type": "text",
                "text": json.dumps(data, ensure_ascii=False),
            }],
            "isError": not data.get("ok", False),
        }
        if modern:
            tool_result["structuredContent"] = data
        return _result(message_id, tool_result)

    return _error(message_id, -32601, "Method not found")


def serve(root, use_approval_dialog=True):
    # Reuse Agent's shared three-choice approval UI. A session-wide grant
    # applies to this stdio Agent process and resets when it exits.
    callback = None if use_approval_dialog and (os.name == "nt" or sys.platform == "darwin") else (lambda _prompt: False)
    agent = Agent(root, approval_callback=callback, device_id=DEVICE_ID)
    try:
        while True:
            raw = sys.stdin.buffer.readline(MAX_LINE_BYTES + 1)
            if not raw:
                break
            if len(raw) > MAX_LINE_BYTES:
                response = _error(None, -32700, "Message exceeds 256 KiB limit")
            else:
                try:
                    payload = json.loads(raw.decode("utf-8"))
                    response = handle_message(payload, agent)
                except (UnicodeError, ValueError, TypeError):
                    response = _error(None, -32700, "Parse error")
            if response is not None:
                sys.stdout.write(
                    json.dumps(response, ensure_ascii=False, separators=(",", ":"))
                    + "\n"
                )
                sys.stdout.flush()
    finally:
        agent.close()


def main():
    parser = argparse.ArgumentParser(description="Chengxu local stdio MCP server")
    parser.add_argument("--root", required=True, help="Authorized workspace root")
    parser.add_argument(
        "--no-approval-dialog",
        action="store_true",
        help="Disable local confirmation dialogs (not recommended)",
    )
    args = parser.parse_args()
    try:
        serve(args.root, use_approval_dialog=not args.no_approval_dialog)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
