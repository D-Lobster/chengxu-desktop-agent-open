
import argparse
import json
import os
from urllib.parse import urlsplit
from urllib.request import Request
from agent import opener_for_url


def rpc(base, token, method, params=None):
    request = Request(
        base + "/mcp",
        data=json.dumps({
            "jsonrpc": "2.0",
            "id": 1,
            "method": method,
            "params": params or {},
        }).encode(),
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "Authorization": "Bearer " + token,
        },
        method="POST",
    )
    with opener_for_url(base).open(request, timeout=360) as response:
        return json.loads(response.read())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--server", default="http://127.0.0.1:8765")
    parser.add_argument(
        "tool",
        choices=[
            "list_devices",
            "device_status",
            "list_directory",
            "read_file",
            "write_file",
            "create_directory",
            "search_files",
            "run_command",
            "run_task",
            "start_background_task",
            "list_tasks",
            "get_task_status",
            "read_task_logs",
            "stop_task",
            "tools",
        ],
    )
    parser.add_argument("value", nargs="?")
    parser.add_argument("--device", default=os.environ.get("DC_DEVICE_ID", "device-a"))
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--content")
    parser.add_argument("--mode", choices=["rewrite", "append"], default="rewrite")
    parser.add_argument("--path", default=".")
    parser.add_argument("--pattern", default="*")
    parser.add_argument("--case-sensitive", action="store_true")
    parser.add_argument("--max-results", type=int, default=100)
    parser.add_argument("--timeout", type=int, default=60)
    parser.add_argument("--cwd", default=".")
    parser.add_argument("--stream", choices=["stdout", "stderr", "both"], default="both")
    parser.add_argument("--max-bytes", type=int, default=16384)
    parser.add_argument("--tail", action="store_true")
    args = parser.parse_args()

    url = urlsplit(args.server)
    if url.scheme != "https" and not (
        url.scheme == "http" and url.hostname in ("127.0.0.1", "localhost", "::1")
    ):
        raise SystemExit("Use HTTPS for remote relay")

    token = os.environ["DC_CLIENT_TOKEN"]
    base = args.server.rstrip("/")
    rpc(
        base,
        token,
        "initialize",
        {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "Chengxu CLI", "version": "0.4"},
        },
    )

    tool_args = (
        {} if args.tool in ("tools", "list_devices")
        else {"device_id": args.device}
    )
    if args.value is not None:
        if args.tool == "run_task":
            tool_args["task"] = args.value
        elif args.tool == "run_command":
            tool_args["command"] = args.value
            tool_args["timeout_seconds"] = args.timeout
        elif args.tool == "start_background_task":
            tool_args["command"] = args.value
            tool_args["cwd"] = args.cwd
        elif args.tool in ("get_task_status", "read_task_logs", "stop_task"):
            tool_args["task_id"] = args.value
        elif args.tool == "search_files":
            tool_args["query"] = args.value
        else:
            tool_args["path"] = args.value

    if args.tool in ("start_background_task", "get_task_status", "read_task_logs", "stop_task") and args.value is None:
        parser.error(args.tool + " requires a command or task ID")

    if args.tool == "read_task_logs":
        tool_args["stream"] = args.stream
        tool_args["offset"] = args.offset
        tool_args["max_bytes"] = args.max_bytes
        tool_args["tail"] = args.tail

    if args.tool == "search_files":
        tool_args["path"] = args.path
        tool_args["file_pattern"] = args.pattern
        tool_args["case_sensitive"] = args.case_sensitive
        tool_args["max_results"] = args.max_results

    if args.tool == "read_file":
        tool_args["offset"] = args.offset
    if args.tool == "write_file":
        if args.value is None or args.content is None:
            parser.error("write_file requires a path and --content")
        tool_args["content"] = args.content
        tool_args["mode"] = args.mode

    result = rpc(
        base,
        token,
        "tools/list" if args.tool == "tools"
        else "tools/call",
        {} if args.tool == "tools"
        else {"name": args.tool, "arguments": tool_args},
    )
    print(json.dumps(result, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()

