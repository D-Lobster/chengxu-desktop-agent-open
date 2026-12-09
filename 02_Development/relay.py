"""Multi-device development relay; keep behind an authenticated HTTPS proxy for remote use."""
import argparse
import hmac
import json
import os
import secrets
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer as _HTTPServer
from socketserver import TCPServer

HEARTBEAT_TIMEOUT = 5.0
POLL_WAIT = 4.0
MAX_REQUEST_BYTES = 262144
MAX_WRITE_BYTES = 128 * 1024
DEVICE = {"type": "string", "minLength": 1}


TOOLS = [
    {
        "name": "list_devices",
        "description": "List registered devices and their connection status.",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "device_status",
        "description": "Report the selected device connection status.",
        "inputSchema": {
            "type": "object",
            "properties": {"device_id": DEVICE},
            "required": ["device_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "list_directory",
        "description": "List entries in an authorized workspace directory.",
        "inputSchema": {
            "type": "object",
            "properties": {"device_id": DEVICE, "path": {"type": "string"}},
            "required": ["device_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "read_file",
        "description": "Read UTF-8 text; use next_offset to continue at a character boundary.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "device_id": DEVICE,
                "path": {"type": "string"},
                "offset": {"type": "integer", "minimum": 0},
            },
            "required": ["device_id", "path"],
            "additionalProperties": False,
        },
    },
    {
        "name": "create_directory",
        "description": "Create a directory and any missing parent directories inside the authorized workspace.",
        "inputSchema": {
            "type": "object",
            "properties": {"device_id": DEVICE, "path": {"type": "string"}},
            "required": ["device_id", "path"],
            "additionalProperties": False,
        },
    },
    {
        "name": "search_files",
        "description": "Search text in files inside the authorized workspace.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "device_id": DEVICE,
                "query": {"type": "string", "minLength": 1, "maxLength": 512},
                "path": {"type": "string"},
                "file_pattern": {"type": "string", "minLength": 1, "maxLength": 256},
                "case_sensitive": {"type": "boolean"},
                "max_results": {"type": "integer", "minimum": 1, "maximum": 200},
            },
            "required": ["device_id", "query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "write_file",
        "description": "Create, overwrite, or append UTF-8 text inside the authorized workspace.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "device_id": DEVICE,
                "path": {"type": "string"},
                "content": {"type": "string"},
                "mode": {"type": "string", "enum": ["rewrite", "append"]},
            },
            "required": ["device_id", "path", "content"],
            "additionalProperties": False,
        },
    },
    {
        "name": "run_command",
        "description": "Run a shell command from the authorized workspace after local operator approval.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "device_id": DEVICE,
                "command": {"type": "string", "minLength": 1, "maxLength": 4096},
                "timeout_seconds": {"type": "integer", "minimum": 1, "maximum": 300},
            },
            "required": ["device_id", "command"],
            "additionalProperties": False,
        },
    },
    {
        "name": "run_task",
        "description": "Run a fixed local diagnostic task after the operator approves it.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "device_id": DEVICE,
                "task": {"type": "string", "enum": ["python_version"]},
            },
            "required": ["device_id", "task"],
            "additionalProperties": False,
        },
    },
    {
        "name": "start_background_task",
        "description": "Start an approved background command in the authorized workspace and return its task ID and PID.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "device_id": DEVICE,
                "command": {"type": "string", "minLength": 1, "maxLength": 4096},
                "cwd": {"type": "string", "minLength": 1, "maxLength": 4096},
                "project_id": {"type": "string", "minLength": 32, "maxLength": 32},
            },
            "required": ["device_id", "command"],
            "additionalProperties": False,
        },
    },
    {
        "name": "list_tasks",
        "description": "List current and historical background tasks for the selected device and Workspace, including tasks retained across Agent restarts.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "device_id": DEVICE,
                "project_id": {"type": "string", "minLength": 32, "maxLength": 32},
                "max_results": {"type": "integer", "minimum": 1, "maximum": 200},
            },
            "required": ["device_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_task_status",
        "description": "Get a background task status, PID, working directory, exit code, duration, and final output.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "device_id": DEVICE,
                "task_id": {"type": "string", "minLength": 32, "maxLength": 32},
            },
            "required": ["device_id", "task_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "read_task_logs",
        "description": "Read background task stdout and/or stderr using byte offsets, or read the latest log tail.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "device_id": DEVICE,
                "task_id": {"type": "string", "minLength": 32, "maxLength": 32},
                "stream": {"type": "string", "enum": ["stdout", "stderr", "both"]},
                "offset": {"type": "integer", "minimum": 0},
                "max_bytes": {"type": "integer", "minimum": 1, "maximum": 65536},
                "tail": {"type": "boolean"},
            },
            "required": ["device_id", "task_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "stop_task",
        "description": "Stop only the selected background task process tree started by this Agent.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "device_id": DEVICE,
                "task_id": {"type": "string", "minLength": 32, "maxLength": 32},
            },
            "required": ["device_id", "task_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "list_projects",
        "description": "List projects registered on the selected device and inside its authorized Workspace.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "device_id": DEVICE,
                "include_archived": {"type": "boolean"},
                "max_results": {"type": "integer", "minimum": 1, "maximum": 200},
            },
            "required": ["device_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "register_project",
        "description": "Register an existing project directory relative to the authorized Workspace. This stores metadata only and never copies project files.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "device_id": DEVICE,
                "path": {"type": "string", "minLength": 1, "maxLength": 4096},
                "name": {"type": "string", "minLength": 1, "maxLength": 128},
                "project_type": {"type": "string", "enum": ["embedded", "mobile", "web", "desktop", "other"]},
                "description": {"type": "string", "maxLength": 2000},
                "chip_family": {"type": "string", "maxLength": 80},
                "chip_model": {"type": "string", "maxLength": 80},
                "board": {"type": "string", "maxLength": 128},
                "sdk_name": {"type": "string", "maxLength": 128},
                "sdk_version": {"type": "string", "maxLength": 80},
                "build_profile": {"type": "string", "enum": ["ts800x-keil", "cmake", "make", "python", "custom"]},
                "build_config_relpath": {"type": "string", "maxLength": 4096},
                "handoff_relpath": {"type": "string", "maxLength": 4096},
                "progress_relpath": {"type": "string", "maxLength": 4096},
            },
            "required": ["device_id", "path"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_project",
        "description": "Get metadata for a registered project on the selected device.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "device_id": DEVICE,
                "project_id": {"type": "string", "minLength": 32, "maxLength": 32},
            },
            "required": ["device_id", "project_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "update_project",
        "description": "Update registered project metadata without modifying project source files.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "device_id": DEVICE,
                "project_id": {"type": "string", "minLength": 32, "maxLength": 32},
                "name": {"type": "string", "minLength": 1, "maxLength": 128},
                "project_type": {"type": "string", "enum": ["embedded", "mobile", "web", "desktop", "other"]},
                "description": {"type": "string", "maxLength": 2000},
                "chip_family": {"type": "string", "maxLength": 80},
                "chip_model": {"type": "string", "maxLength": 80},
                "board": {"type": "string", "maxLength": 128},
                "sdk_name": {"type": "string", "maxLength": 128},
                "sdk_version": {"type": "string", "maxLength": 80},
                "build_profile": {"type": "string", "enum": ["ts800x-keil", "cmake", "make", "python", "custom"]},
                "build_config_relpath": {"type": "string", "maxLength": 4096},
                "handoff_relpath": {"type": "string", "maxLength": 4096},
                "progress_relpath": {"type": "string", "maxLength": 4096},
            },
            "required": ["device_id", "project_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "archive_project",
        "description": "Soft-archive a registered project without deleting any project files.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "device_id": DEVICE,
                "project_id": {"type": "string", "minLength": 32, "maxLength": 32},
            },
            "required": ["device_id", "project_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "inspect_project",
        "description": "Inspect a registered project and read its current Git branch, commit and dirty state without exposing remote URLs.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "device_id": DEVICE,
                "project_id": {"type": "string", "minLength": 32, "maxLength": 32},
            },
            "required": ["device_id", "project_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "record_evidence",
        "description": "Record a build, test, flash, UART, power, or delivery result for a registered project. Optional artifact files are hashed and must remain inside the project directory.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "device_id": DEVICE,
                "project_id": {"type": "string", "minLength": 32, "maxLength": 32},
                "kind": {"type": "string", "enum": ["build", "test", "flash", "uart", "power", "delivery", "other"]},
                "result": {"type": "string", "enum": ["success", "failure", "warning", "info"]},
                "summary": {"type": "string", "minLength": 1, "maxLength": 4000},
                "artifact_path": {"type": "string", "maxLength": 4096},
                "task_id": {"type": "string", "minLength": 32, "maxLength": 32},
                "source_tool": {"type": "string", "maxLength": 128},
            },
            "required": ["device_id", "project_id", "kind", "result", "summary"],
            "additionalProperties": False,
        },
    },
    {
        "name": "list_evidence",
        "description": "List persistent project evidence, including task results and hashed stdout/stderr log artifacts.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "device_id": DEVICE,
                "project_id": {"type": "string", "minLength": 32, "maxLength": 32},
                "task_id": {"type": "string", "minLength": 32, "maxLength": 32},
                "max_results": {"type": "integer", "minimum": 1, "maximum": 200},
            },
            "required": ["device_id", "project_id"],
            "additionalProperties": False,
        },
    },
]

SUPPORTED_PROTOCOL_VERSIONS = (
    "2026-07-28",
    "2025-11-25",
    "2025-06-18",
    "2025-03-26",
)

for _tool in TOOLS:
    _name = _tool["name"]
    if _name in {
        "list_devices", "device_status", "list_directory", "read_file",
        "search_files", "list_tasks", "get_task_status", "read_task_logs",
        "list_projects", "get_project", "inspect_project", "list_evidence",
    }:
        _tool["annotations"] = {
            "readOnlyHint": True,
            "destructiveHint": False,
            "openWorldHint": False,
        }
    elif _name in {
        "write_file", "create_directory", "register_project",
        "update_project", "archive_project", "record_evidence",
    }:
        _tool["annotations"] = {
            "readOnlyHint": False,
            "destructiveHint": _name == "write_file",
            "openWorldHint": False,
        }
    else:
        _tool["annotations"] = {
            "readOnlyHint": False,
            "destructiveHint": True,
            "openWorldHint": True,
        }


class ThreadingHTTPServer(_HTTPServer):
    request_queue_size = 64
    daemon_threads = True

    def server_bind(self):
        # HTTPServer.server_bind() performs reverse DNS on the bind address.
        # A loopback MCP service does not need a hostname lookup to bind.
        TCPServer.server_bind(self)
        self.server_name = self.server_address[0]
        self.server_port = self.server_address[1]

    def handle_error(self, request, client_address):
        error = sys.exc_info()[1]
        if isinstance(
            error,
            (ConnectionResetError, ConnectionAbortedError, BrokenPipeError),
        ):
            return
        super().handle_error(request, client_address)


class Relay:
    def __init__(self, devices, heartbeat_timeout=HEARTBEAT_TIMEOUT):
        self.cv = threading.Condition()
        self.jobs = {}
        self.timeout = heartbeat_timeout
        self.devices = {device: {"session": None, "seen": 0} for device in devices}

    def _fail_session(self, device, reason):
        current = self.devices[device]
        old_session = current["session"]
        current["session"] = None
        for job in self.jobs.values():
            if (
                job["device"] == device
                and job["session"] == old_session
                and "result" not in job
            ):
                job["result"] = {
                    "ok": False,
                    "error": reason,
                    "execution_uncertain": job["state"] == "assigned",
                }
        self.cv.notify_all()

    def _online(self, device):
        current = self.devices[device]
        if (
            current["session"]
            and time.monotonic() - current["seen"] >= self.timeout
        ):
            self._fail_session(
                device,
                "Device heartbeat expired; do not automatically retry",
            )
        return current["session"] is not None

    def register(self, device, session):
        with self.cv:
            current = self.devices[device]
            if self._online(device) and current["session"] != session:
                return False
            current.update(session=session, seen=time.monotonic())
            self.cv.notify_all()
            return True

    def _valid(self, device, session):
        return self._online(device) and self.devices[device]["session"] == session

    def heartbeat(self, device, session):
        with self.cv:
            if not self._valid(device, session):
                return False
            self.devices[device]["seen"] = time.monotonic()
            return True

    def disconnect(self, device, session):
        with self.cv:
            if not self._valid(device, session):
                return False
            self._fail_session(
                device,
                "Device disconnected; do not automatically retry",
            )
            return True

    def dispatch(self, name, args):
        with self.cv:
            if name == "list_devices":
                return {
                    "ok": True,
                    "devices": [
                        {"device_id": device, "online": self._online(device)}
                        for device in self.devices
                    ],
                }

            device = args["device_id"]
            if device not in self.devices:
                return {"ok": False, "error": "Unknown device"}

            online = self._online(device)
            if name == "device_status":
                return {"ok": True, "device_id": device, "online": online}
            if not online:
                return {"ok": False, "error": "Agent offline"}
            if sum(job["device"] == device for job in self.jobs.values()) >= 8:
                return {"ok": False, "error": "Device queue full"}

            job_id = str(uuid.uuid4())
            job = {
                "id": job_id,
                "device": device,
                "session": self.devices[device]["session"],
                "name": name,
                "args": {key: value for key, value in args.items() if key != "device_id"},
                "state": "queued",
            }
            self.jobs[job_id] = job
            self.cv.notify_all()
            task_timeout = (
                args.get("timeout_seconds", 60)
                if name == "run_command"
                else 40
            )
            deadline = time.monotonic() + task_timeout + (
                20 if name == "run_command" else 0
            )

            try:
                while "result" not in job:
                    self._online(device)
                    if "result" in job:
                        break
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        return {
                            "ok": False,
                            "error": "Task timed out; do not automatically retry",
                            "execution_uncertain": job["state"] == "assigned",
                        }
                    self.cv.wait(min(remaining, 0.25))
                return job["result"]
            finally:
                self.jobs.pop(job_id, None)

    def poll(self, device, session):
        with self.cv:
            deadline = time.monotonic() + POLL_WAIT
            while self._valid(device, session):
                for job in self.jobs.values():
                    if (
                        job["device"] == device
                        and job["session"] == session
                        and job["state"] == "queued"
                        and "result" not in job
                    ):
                        job["state"] = "assigned"
                        return True, {
                            key: job[key] for key in ("id", "name", "args")
                        }
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return True, None
                self.cv.wait(min(remaining, 0.25))
            return False, None

    def complete(self, device, session, job_id, result):
        with self.cv:
            if not self._valid(device, session):
                return False
            job = self.jobs.get(job_id)
            if (
                job
                and job["device"] == device
                and job["session"] == session
                and job["state"] == "assigned"
                and "result" not in job
            ):
                job["result"] = result
                self.cv.notify_all()
                return True
            return False


def validate_tool_arguments(name, args, schema):
    if not isinstance(args, dict):
        return False
    properties = schema["properties"]
    if any(key not in properties for key in args):
        return False
    if any(key not in args for key in schema.get("required", [])):
        return False

    for key, value in args.items():
        spec = properties[key]
        value_type = spec["type"]
        if value_type == "string":
            if not isinstance(value, str):
                return False
            if "enum" in spec and value not in spec["enum"]:
                return False
            if key == "path" and len(value) > 4096:
                return False
            if "minLength" in spec and len(value) < spec["minLength"]:
                return False
            if "maxLength" in spec and len(value) > spec["maxLength"]:
                return False
            if key == "content":
                try:
                    if len(value.encode("utf-8")) > MAX_WRITE_BYTES:
                        return False
                except UnicodeError:
                    return False
        elif value_type == "integer":
            if type(value) is not int or value < spec.get("minimum", 0):
                return False
            if value > min(spec.get("maximum", 2**63 - 1), 2**63 - 1):
                return False
        elif value_type == "boolean":
            if type(value) is not bool:
                return False
        else:
            return False

    if name == "run_task" and args.get("task") != "python_version":
        return False
    return True


def make_handler(relay, agent_tokens, client_token):
    class Handler(BaseHTTPRequestHandler):
        server_version = "ChengxuMCP/0.6.0"

        def send_json(self, status, obj=None):
            data = (
                json.dumps(obj, ensure_ascii=False).encode()
                if obj is not None else b""
            )
            try:
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            except (
                BrokenPipeError,
                ConnectionResetError,
                ConnectionAbortedError,
            ):
                pass

        def auth(self, token):
            return hmac.compare_digest(
                self.headers.get("Authorization", ""),
                "Bearer " + token,
            )

        def _origin_allowed(self):
            origin = self.headers.get("Origin")
            if not origin:
                return True
            configured = os.environ.get(
                "CHENGXU_ALLOWED_ORIGINS",
                "http://localhost,http://127.0.0.1",
            )
            allowed = {
                item.strip().rstrip("/")
                for item in configured.split(",")
                if item.strip()
            }
            return origin.rstrip("/") in allowed

        def _accepts(self, media_type):
            value = self.headers.get("Accept", "")
            return any(
                item.split(";", 1)[0].strip().lower() == media_type
                for item in value.split(",")
            )

        def _mcp_response(self, status, payload=None):
            data = (
                json.dumps(payload, ensure_ascii=False).encode("utf-8")
                if payload is not None else b""
            )
            try:
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                if data:
                    self.wfile.write(data)
            except (
                BrokenPipeError,
                ConnectionResetError,
                ConnectionAbortedError,
            ):
                pass

        def _rpc_error(self, message_id, code, message, data=None):
            error_value = {"code": code, "message": message}
            if data is not None:
                error_value["data"] = data
            return {"jsonrpc": "2.0", "id": message_id, "error": error_value}

        def _rpc_result(self, message_id, result):
            return {"jsonrpc": "2.0", "id": message_id, "result": result}

        def _mcp_call(self, payload):
            message_id = payload.get("id")
            method = payload.get("method")
            params = payload.get("params", {})
            if (
                payload.get("jsonrpc") != "2.0"
                or not isinstance(method, str)
                or not method
                or ("id" in payload and (
                    isinstance(message_id, bool)
                    or not isinstance(message_id, (str, int, float))
                    or message_id is None
                ))
                or not isinstance(params, dict)
            ):
                return 400, self._rpc_error(
                    message_id, -32600, "Invalid Request"
                )

            is_notification = "id" not in payload
            if is_notification:
                if not method.startswith("notifications/"):
                    return 400, self._rpc_error(
                        None, -32600, "Request id is required"
                    )
                return 202, None

            meta = params.get("_meta", {})
            if not isinstance(meta, dict):
                meta = {}
            modern_version = "2026-07-28"
            requested_version = meta.get(
                "io.modelcontextprotocol/protocolVersion"
            )
            version_header = self.headers.get("MCP-Protocol-Version")
            if version_header and version_header not in SUPPORTED_PROTOCOL_VERSIONS:
                return 400, self._rpc_error(
                    message_id,
                    -32022,
                    "Unsupported protocol version",
                    {"supported": list(SUPPORTED_PROTOCOL_VERSIONS), "requested": version_header},
                )
            if requested_version and requested_version not in SUPPORTED_PROTOCOL_VERSIONS:
                return 400, self._rpc_error(
                    message_id,
                    -32022,
                    "Unsupported protocol version",
                    {"supported": list(SUPPORTED_PROTOCOL_VERSIONS), "requested": requested_version},
                )
            modern = (
                method == "server/discover"
                or requested_version == modern_version
                or version_header == modern_version
            )

            if modern:
                if version_header != modern_version:
                    return 400, self._rpc_error(
                        message_id, -32020,
                        "Missing or unsupported MCP-Protocol-Version header",
                    )
                if requested_version != version_header:
                    return 400, self._rpc_error(
                        message_id, -32020,
                        "MCP-Protocol-Version does not match request _meta",
                    )
                if self.headers.get("Mcp-Method") != method:
                    return 400, self._rpc_error(
                        message_id, -32020,
                        "Mcp-Method does not match JSON-RPC method",
                    )
                client_info = meta.get("io.modelcontextprotocol/clientInfo")
                client_capabilities = meta.get(
                    "io.modelcontextprotocol/clientCapabilities"
                )
                if not isinstance(client_info, dict) or not isinstance(
                    client_capabilities, dict
                ):
                    return 400, self._rpc_error(
                        message_id, -32602,
                        "Modern MCP requests require clientInfo and clientCapabilities in _meta",
                    )
                if method == "tools/call":
                    tool_name = params.get("name")
                    if self.headers.get("Mcp-Name") != tool_name:
                        return 400, self._rpc_error(
                            message_id, -32020,
                            "Mcp-Name does not match tools/call params.name",
                        )

            if method == "server/discover":
                return 200, self._rpc_result(message_id, {
                    "resultType": "complete",
                    "supportedVersions": list(SUPPORTED_PROTOCOL_VERSIONS),
                    "capabilities": {"tools": {"listChanged": False}},
                    "_meta": {
                        "io.modelcontextprotocol/serverInfo": {
                            "name": "Chengxu Desktop Agent",
                            "version": "0.6.0",
                        }
                    },
                    "instructions": (
                        "Chengxu provides authenticated Windows device access. "
                        "File tools are restricted to each Agent's configured Workspace. "
                        "Shell commands and background tasks require local operator approval. "
                        "Workspace is not an operating-system sandbox."
                    ),
                    "ttlMs": 60000,
                    "cacheScope": "private",
                })

            if method == "initialize":
                client_version = params.get("protocolVersion", "2025-03-26")
                if client_version not in (
                    "2025-11-25", "2025-06-18", "2025-03-26"
                ):
                    client_version = "2025-11-25"
                return 200, self._rpc_result(message_id, {
                    "protocolVersion": client_version,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {
                        "name": "Chengxu Desktop Agent",
                        "version": "0.6.0",
                    },
                    "instructions": (
                        "Chengxu provides authenticated Windows device access. "
                        "File tools are restricted to each Agent's configured Workspace. "
                        "Shell commands and background tasks require local operator approval."
                    ),
                })

            if method == "ping":
                return 200, self._rpc_result(message_id, {})

            if method == "tools/list":
                result = {"tools": TOOLS}
                if modern:
                    result.update({"ttlMs": 60000, "cacheScope": "private"})
                return 200, self._rpc_result(message_id, result)

            if method == "tools/call":
                name = params.get("name")
                args = params.get("arguments", {})
                schema = next(
                    (tool["inputSchema"] for tool in TOOLS if tool["name"] == name),
                    None,
                )
                if not schema or not validate_tool_arguments(name, args, schema):
                    return 200, self._rpc_error(
                        message_id, -32602, "Invalid tool or arguments"
                    )
                result = relay.dispatch(name, args)
                return 200, self._rpc_result(message_id, {
                    "content": [{
                        "type": "text",
                        "text": json.dumps(result, ensure_ascii=False),
                    }],
                    **({"structuredContent": result} if modern else {}),
                    "isError": not result.get("ok", False),
                })

            return (
                (404, self._rpc_error(message_id, -32601, "Method not found"))
                if modern
                else (200, self._rpc_error(message_id, -32601, "Method not found"))
            )

        def do_GET(self):
            if self.path == "/healthz":
                return self._mcp_response(200, {
                    "ok": True,
                    "service": "chengxu-mcp",
                    "version": "0.6.0",
                })
            if self.path == "/mcp":
                if not self.auth(client_token):
                    return self._mcp_response(401, {"error": "Unauthorized"})
                self.send_response(405)
                self.send_header("Allow", "POST")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            return self._mcp_response(404, {"error": "Not found"})

        def do_DELETE(self):
            if self.path != "/mcp":
                return self._mcp_response(404, {"error": "Not found"})
            if not self.auth(client_token):
                return self._mcp_response(401, {"error": "Unauthorized"})
            self.send_response(405)
            self.send_header("Allow", "POST")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_POST(self):
            route = self.path
            if route not in (
                "/agent/register",
                "/agent/heartbeat",
                "/agent/disconnect",
                "/agent/poll",
                "/agent/result",
                "/mcp",
            ):
                return self._mcp_response(404, {"error": "Not found"})

            # Read the bounded request body before rejecting credentials or
            # transport headers. This avoids resetting clients still sending
            # a request body on Windows.
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= MAX_REQUEST_BYTES:
                    return self._mcp_response(413, {"error": "Request body size is invalid"})
                raw_body = self.rfile.read(size)
                if len(raw_body) != size:
                    return self._mcp_response(400, {"error": "Incomplete request body"})
            except (ValueError, TypeError):
                return self._mcp_response(400, {"error": "Invalid Content-Length"})
            except (
                ConnectionResetError,
                ConnectionAbortedError,
                BrokenPipeError,
            ):
                return

            if route == "/mcp":
                if not self.auth(client_token):
                    return self._mcp_response(401, {"error": "Unauthorized"})
                if not self._origin_allowed():
                    return self._mcp_response(403, {"error": "Origin not allowed"})
                if self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower() != "application/json":
                    return self._mcp_response(415, {"error": "Content-Type must be application/json"})
                if not self._accepts("application/json") or not self._accepts("text/event-stream"):
                    return self._mcp_response(406, {"error": "Accept must include application/json and text/event-stream"})

            device = None
            if route != "/mcp":
                device = next(
                    (name for name, token in agent_tokens.items() if self.auth(token)),
                    None,
                )
                if device is None:
                    return self._mcp_response(401, {"error": "Unauthorized"})

            try:
                payload = json.loads(raw_body)
            except (ValueError, TypeError, UnicodeError):
                if route == "/mcp":
                    return self._mcp_response(
                        400, self._rpc_error(None, -32700, "Parse error")
                    )
                return self._mcp_response(400, {"error": "Invalid JSON"})

            if not isinstance(payload, dict):
                if route == "/mcp":
                    return self._mcp_response(
                        400, self._rpc_error(None, -32600, "Invalid Request")
                    )
                return self._mcp_response(400, {"error": "Invalid JSON object"})

            if device is not None:
                session = payload.get("session")
                if payload.get("device_id") != device:
                    return self._mcp_response(403, {"error": "Device identity mismatch"})
                if (
                    not isinstance(session, str)
                    or len(session) != 32
                    or any(char not in "0123456789abcdef" for char in session)
                ):
                    return self._mcp_response(400, {"error": "Invalid session"})

                if route == "/agent/register":
                    ok = relay.register(device, session)
                elif route == "/agent/heartbeat":
                    ok = relay.heartbeat(device, session)
                elif route == "/agent/disconnect":
                    ok = relay.disconnect(device, session)
                elif route == "/agent/poll":
                    ok, job = relay.poll(device, session)
                    if ok:
                        return self._mcp_response(200, {"job": job})
                else:
                    if (
                        not isinstance(payload.get("id"), str)
                        or not isinstance(payload.get("result"), dict)
                    ):
                        return self._mcp_response(400, {"error": "Invalid result"})
                    accepted = relay.complete(
                        device, session, payload["id"], payload["result"]
                    )
                    return self._mcp_response(200, {"accepted": accepted})
                return self._mcp_response(200 if ok else 409, {"ok": ok})

            status, response = self._mcp_call(payload)
            if status == 202:
                self.send_response(202)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            return self._mcp_response(status, response)

    return Handler


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()

    client_token = os.environ.get("DC_CLIENT_TOKEN", "")
    try:
        agent_tokens = json.loads(os.environ["DC_DEVICE_TOKENS"])
    except (KeyError, ValueError):
        raise SystemExit("Set DC_DEVICE_TOKENS as a JSON object.")

    if (
        not isinstance(agent_tokens, dict)
        or not agent_tokens
        or not all(
            isinstance(device, str)
            and device
            and isinstance(token, str)
            and len(token) >= 32
            for device, token in agent_tokens.items()
        )
        or len(client_token) < 32
        or len(set([client_token, *agent_tokens.values()])) != len(agent_tokens) + 1
    ):
        raise SystemExit(
            "Use distinct tokens of at least 32 characters per device and client."
        )

    server = ThreadingHTTPServer(
        ("127.0.0.1", args.port),
        make_handler(Relay(agent_tokens), agent_tokens, client_token),
    )
    print(
        f"Chengxu MCP http://127.0.0.1:{args.port}/mcp (loopback only)",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
