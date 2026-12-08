import ctypes
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from ctypes import wintypes
from pathlib import Path


if os.name != "nt":
    raise unittest.SkipTest("This interactive lifecycle test requires Windows.")

DEV = Path(__file__).resolve().parent
ROOT = DEV.parent
WORKSPACE = DEV / "workspace"
SECRET_DIR = DEV / "local-secrets"
CREATE_NEW_CONSOLE = 0x00000010
STDIN_HANDLE = -10
GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
FILE_SHARE_READ = 0x00000001
FILE_SHARE_WRITE = 0x00000002
OPEN_EXISTING = 3
KEY_EVENT = 0x0001
CTRL_C_EVENT = 0
WAIT_OBJECT_0 = 0
WAIT_TIMEOUT = 0x102
STILL_ACTIVE = 259
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
SYNCHRONIZE = 0x00100000

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
user32 = ctypes.WinDLL("user32", use_last_error=True)


class CHAR_UNION(ctypes.Union):
    _fields_ = [
        ("UnicodeChar", wintypes.WCHAR),
        ("AsciiChar", wintypes.CHAR),
    ]


class KEY_EVENT_RECORD(ctypes.Structure):
    _fields_ = [
        ("bKeyDown", wintypes.BOOL),
        ("wRepeatCount", wintypes.WORD),
        ("wVirtualKeyCode", wintypes.WORD),
        ("wVirtualScanCode", wintypes.WORD),
        ("uChar", CHAR_UNION),
        ("dwControlKeyState", wintypes.DWORD),
    ]


class EVENT_UNION(ctypes.Union):
    _fields_ = [
        ("KeyEvent", KEY_EVENT_RECORD),
        ("Padding", ctypes.c_byte * 16),
    ]


class INPUT_RECORD(ctypes.Structure):
    _fields_ = [
        ("EventType", wintypes.WORD),
        ("Event", EVENT_UNION),
    ]


kernel32.FreeConsole.restype = wintypes.BOOL
kernel32.AttachConsole.argtypes = [wintypes.DWORD]
kernel32.AttachConsole.restype = wintypes.BOOL
kernel32.CreateFileW.argtypes = [
    wintypes.LPCWSTR,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.LPVOID,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.HANDLE,
]
kernel32.CreateFileW.restype = wintypes.HANDLE
kernel32.WriteConsoleInputW.argtypes = [
    wintypes.HANDLE,
    ctypes.POINTER(INPUT_RECORD),
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
]
kernel32.WriteConsoleInputW.restype = wintypes.BOOL
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL
kernel32.SetConsoleCtrlHandler.argtypes = [wintypes.LPVOID, wintypes.BOOL]
kernel32.SetConsoleCtrlHandler.restype = wintypes.BOOL
kernel32.GenerateConsoleCtrlEvent.argtypes = [wintypes.DWORD, wintypes.DWORD]
kernel32.GenerateConsoleCtrlEvent.restype = wintypes.BOOL
kernel32.OpenProcess.argtypes = [
    wintypes.DWORD,
    wintypes.BOOL,
    wintypes.DWORD,
]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.GetExitCodeProcess.argtypes = [
    wintypes.HANDLE,
    ctypes.POINTER(wintypes.DWORD),
]
kernel32.GetExitCodeProcess.restype = wintypes.BOOL
kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
kernel32.WaitForSingleObject.restype = wintypes.DWORD


def check_win32(ok, operation):
    if not ok:
        raise ctypes.WinError(ctypes.get_last_error(), operation)


def attach_console(pid):
    kernel32.FreeConsole()
    check_win32(kernel32.AttachConsole(pid), "AttachConsole")


def send_console_key(pid, key, enter=False):
    attach_console(pid)
    handle = kernel32.CreateFileW(
        "CONIN$",
        GENERIC_READ | GENERIC_WRITE,
        FILE_SHARE_READ | FILE_SHARE_WRITE,
        None,
        OPEN_EXISTING,
        0,
        None,
    )
    invalid = ctypes.c_void_p(-1).value
    check_win32(handle not in (None, invalid), "Open CONIN$")
    try:
        keys = [key]
        if enter:
            keys.append("\r")
        records = (INPUT_RECORD * (len(keys) * 2))()
        index = 0
        for char in keys:
            virtual_key = ord(char.upper()) if char != "\r" else 0x0D
            scan_code = user32.MapVirtualKeyW(virtual_key, 0)
            for key_down in (True, False):
                event = KEY_EVENT_RECORD()
                event.bKeyDown = key_down
                event.wRepeatCount = 1
                event.wVirtualKeyCode = virtual_key
                event.wVirtualScanCode = scan_code
                event.uChar.UnicodeChar = char
                event.dwControlKeyState = 0
                records[index].EventType = KEY_EVENT
                records[index].Event.KeyEvent = event
                index += 1
        written = wintypes.DWORD()
        check_win32(
            kernel32.WriteConsoleInputW(
                handle, records, len(records), ctypes.byref(written)
            ),
            "WriteConsoleInputW",
        )
        if written.value != len(records):
            raise RuntimeError(
                "Console input wrote %d of %d records"
                % (written.value, len(records))
            )
    finally:
        kernel32.CloseHandle(handle)
        kernel32.FreeConsole()


def send_ctrl_c(pid):
    attach_console(pid)
    try:
        # Ignore CTRL+C only in this harness process; the Agent must receive it.
        check_win32(
            kernel32.SetConsoleCtrlHandler(None, True),
            "SetConsoleCtrlHandler(ignore)",
        )
        check_win32(
            kernel32.GenerateConsoleCtrlEvent(CTRL_C_EVENT, 0),
            "GenerateConsoleCtrlEvent(CTRL_C_EVENT)",
        )
        time.sleep(0.2)
        kernel32.SetConsoleCtrlHandler(None, False)
    finally:
        kernel32.FreeConsole()


def process_exit_code(pid):
    handle = kernel32.OpenProcess(
        PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE, False, pid
    )
    if not handle:
        return None
    try:
        code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return None
        return code.value
    finally:
        kernel32.CloseHandle(handle)


def wait_process_gone(pid, timeout=8):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        code = process_exit_code(pid)
        if code is None or code != STILL_ACTIVE:
            return True
        time.sleep(0.1)
    return False


def parse_cmd_environment(path):
    values = {}
    for line in Path(path).read_text(encoding="ascii").splitlines():
        line = line.strip()
        if line.lower().startswith('set "') and line.endswith('"'):
            key_value = line[5:-1]
            if "=" in key_value:
                key, value = key_value.split("=", 1)
                values[key] = value
    return values


def ensure_credentials():
    expected = [
        "relay.cmd",
        "agent-a.cmd",
        "agent-b.cmd",
        "client.cmd",
    ]
    if not all((SECRET_DIR / name).is_file() for name in expected):
        result = subprocess.run(
            [sys.executable, "setup.py"],
            cwd=DEV,
            capture_output=True,
            text=True,
            timeout=15,
        )
        if result.returncode:
            raise RuntimeError("setup.py failed: " + result.stderr[-2000:])
    return {
        "relay": parse_cmd_environment(SECRET_DIR / "relay.cmd"),
        "agent": parse_cmd_environment(SECRET_DIR / "agent-a.cmd"),
        "client": parse_cmd_environment(SECRET_DIR / "client.cmd"),
    }


def rpc_tool(name, value=None, options=None, env=None, timeout=30):
    args = [sys.executable, "client.py", name]
    if value is not None:
        args.append(value)
    for key, option_value in (options or {}).items():
        if option_value is None:
            args.append(key)
        else:
            args.extend([key, str(option_value)])
    result = subprocess.run(
        args,
        cwd=DEV,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    if result.returncode:
        raise RuntimeError(
            "%s CLI failed (%d): %s"
            % (name, result.returncode, result.stderr[-2000:])
        )
    response = json.loads(result.stdout)
    content = response.get("result", {}).get("content", [])
    if not content:
        raise RuntimeError("%s returned no MCP content: %r" % (name, response))
    return json.loads(content[0]["text"])


def start_approved_task(agent_pid, command, client_env, approval_delay=0.8):
    args = [
        sys.executable,
        "client.py",
        "start_background_task",
        command,
        "--cwd",
        ".",
    ]
    client = subprocess.Popen(
        args,
        cwd=DEV,
        env=client_env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    try:
        # The key is queued in the Agent's real console input buffer.
        time.sleep(approval_delay)
        if approval_delay >= 5:
            status = rpc_tool("device_status", env=client_env)
            if not status.get("online"):
                raise RuntimeError("Agent heartbeat stopped during approval wait")
        send_console_key(agent_pid, "y")
        stdout, stderr = client.communicate(timeout=25)
    except Exception:
        if client.poll() is None:
            client.kill()
        client.communicate(timeout=5)
        raise
    if client.returncode:
        raise RuntimeError("MCP start command failed: " + stderr[-2000:])
    response = json.loads(stdout)
    text = response["result"]["content"][0]["text"]
    result = json.loads(text)
    if not result.get("ok"):
        raise RuntimeError("Background task was not approved: " + text)
    return result


def start_denied_task(agent_pid, command, client_env):
    args = [
        sys.executable,
        "client.py",
        "start_background_task",
        command,
        "--cwd",
        ".",
    ]
    client = subprocess.Popen(
        args,
        cwd=DEV,
        env=client_env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    try:
        time.sleep(0.8)
        send_console_key(agent_pid, "n")
        stdout, stderr = client.communicate(timeout=25)
    except Exception:
        if client.poll() is None:
            client.kill()
        client.communicate(timeout=5)
        raise
    if client.returncode:
        raise RuntimeError("MCP denied-call transport failed: " + stderr[-2000:])
    response = json.loads(stdout)
    text = response["result"]["content"][0]["text"]
    result = json.loads(text)
    if result.get("ok") or result.get("error") != "Operator did not approve":
        raise RuntimeError("Negative approval path failed: " + text)
    return result


def wait_for_device(client_env, expected_online, timeout=15):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = rpc_tool("list_devices", env=client_env)
        device = next(
            (item for item in result.get("devices", [])
             if item.get("device_id") == "device-a"),
            None,
        )
        if device and device.get("online") is expected_online:
            return result
        time.sleep(0.25)
    raise RuntimeError(
        "device-a did not reach online=%s" % expected_online
    )


def wait_for_task_log(task_id, client_env, marker, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = rpc_tool(
            "read_task_logs",
            task_id,
            {
                "--stream": "stdout",
                "--tail": None,
                "--max-bytes": 4096,
            },
            env=client_env,
        )
        text = result["streams"]["stdout"]["text"]
        if marker in text:
            return text
        time.sleep(0.25)
    raise RuntimeError("Task log marker not found: " + marker)


def child_pid_from_log(text):
    match = re.search(r"CHILD_PID=(\d+)", text)
    if not match:
        raise RuntimeError("Child PID marker missing from log: " + text[-1000:])
    return int(match.group(1))


def probe_real_console_input():
    with tempfile.TemporaryDirectory(prefix="chengxu-console-probe-") as temp:
        result_path = Path(temp) / "result.txt"
        ready_path = Path(temp) / "ready.txt"
        child_script = Path(temp) / "probe_child.py"
        child_script.write_text(
            "import msvcrt, sys\n"
            "from pathlib import Path\n"
            "Path(sys.argv[2]).write_text(str(sys.stdin.isatty()))\n"
            "key = msvcrt.getwch()\n"
            "Path(sys.argv[1]).write_text(str(sys.stdin.isatty()) + '|' + key)\n",
            encoding="utf-8",
        )
        child = subprocess.Popen(
            [sys.executable, "-u", str(child_script), str(result_path), str(ready_path)],
            creationflags=CREATE_NEW_CONSOLE,
        )
        try:
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline and not ready_path.exists():
                if child.poll() is not None:
                    raise RuntimeError("Console probe exited early")
                time.sleep(0.05)
            if not ready_path.exists():
                raise RuntimeError("Console probe did not become ready")
            send_console_key(child.pid, "y")
            child.wait(timeout=8)
            result = result_path.read_text(encoding="utf-8")
            if result != "True|y":
                raise RuntimeError("Console input probe mismatch: " + result)
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=5)


def main():
    print("[1/9] Verify real Windows console input (TTY + msvcrt)", flush=True)
    probe_real_console_input()
    print("PASS: separate console reports TTY=True and msvcrt receives y", flush=True)

    print("[2/9] Prepare isolated local demo credentials", flush=True)
    credentials = ensure_credentials()
    relay_env = os.environ.copy()
    relay_env.update(credentials["relay"])
    agent_env = os.environ.copy()
    agent_env.update(credentials["agent"])
    client_env = os.environ.copy()
    client_env.update(credentials["client"])
    agent_log = Path(tempfile.gettempdir()) / "chengxu-agent-console-test.log"

    relay = None
    agent = None
    active_client = None
    before_task_dirs = set(
        Path(tempfile.gettempdir()).glob("chengxu-agent-tasks-*")
    )
    try:
        print("[3/9] Start Relay and Agent in separate real consoles", flush=True)
        relay = subprocess.Popen(
            [sys.executable, "relay.py"],
            cwd=DEV,
            env=relay_env,
            creationflags=CREATE_NEW_CONSOLE,
        )
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            try:
                with socket.create_connection(("127.0.0.1", 8765), timeout=0.25):
                    break
            except OSError:
                if relay.poll() is not None:
                    raise RuntimeError("Relay exited during startup")
                time.sleep(0.1)
        else:
            raise RuntimeError("Relay did not listen on 127.0.0.1:8765")

        agent = subprocess.Popen(
            [
                sys.executable,
                "agent.py",
                "--device",
                "device-a",
                "--server",
                "http://127.0.0.1:8765",
                "--root",
                str(WORKSPACE),
                "--log",
                str(agent_log),
            ],
            cwd=DEV,
            env=agent_env,
            creationflags=CREATE_NEW_CONSOLE,
        )
        wait_for_device(client_env, True)
        print("PASS: Relay and Agent registered", flush=True)

        print("[4/9] Verify real negative approval (press n)", flush=True)
        denied_marker = WORKSPACE / "denied-approval-marker.txt"
        if denied_marker.exists():
            denied_marker.unlink()
        denied_command = subprocess.list2cmdline(
            [
                sys.executable,
                "-c",
                "from pathlib import Path; Path('denied-approval-marker.txt').write_text('executed')",
            ]
        )
        start_denied_task(agent.pid, denied_command, client_env)
        if denied_marker.exists():
            raise RuntimeError("Denied command unexpectedly executed")
        print("PASS: n rejects the command and no marker file is created", flush=True)

        print("[5/9] Verify real positive approval and task lifecycle", flush=True)
        task_code = (
            "import os,signal,time; "
            "print('CHILD_PID='+str(os.getpid()),flush=True); "
            "signal.signal(signal.SIGINT,signal.SIG_IGN); time.sleep(120)"
        )
        task_command = subprocess.list2cmdline(
            [sys.executable, "-u", "-c", task_code]
        )
        started = start_approved_task(
            agent.pid, task_command, client_env, approval_delay=6.0
        )
        task_id = started["task_id"]
        shell_pid = started["pid"]
        log_text = wait_for_task_log(task_id, client_env, "CHILD_PID=")
        child_pid = child_pid_from_log(log_text)
        status = rpc_tool("get_task_status", task_id, env=client_env)
        if status["status"] != "running" or status["pid"] != shell_pid:
            raise RuntimeError("Task status/PID mismatch: " + repr(status))
        if not status.get("job_managed"):
            raise RuntimeError("Windows task is not protected by a Job Object")
        stopped = rpc_tool("stop_task", task_id, env=client_env)
        if stopped.get("status") != "stopped" or not stopped.get("stopped"):
            raise RuntimeError("Task stop did not complete: " + repr(stopped))
        if not wait_process_gone(shell_pid) or not wait_process_gone(child_pid):
            raise RuntimeError("Stopped task process tree still has a live process")
        print("PASS: y approves after 6s; heartbeat remains online; stdout/PID/status and targeted stop pass", flush=True)

        print("[6/9] Force-terminate Agent with a live task; verify Windows Job Object cleanup", flush=True)
        forced = start_approved_task(agent.pid, task_command, client_env)
        forced_task_id = forced["task_id"]
        forced_shell_pid = forced["pid"]
        forced_log = wait_for_task_log(
            forced_task_id, client_env, "CHILD_PID="
        )
        forced_child_pid = child_pid_from_log(forced_log)
        forced_task_dirs = [
            path
            for path in Path(tempfile.gettempdir()).glob("chengxu-agent-tasks-*")
            if path not in before_task_dirs
        ]
        if not forced_task_dirs:
            raise RuntimeError("Agent task log directory was not created")
        agent.kill()
        agent.wait(timeout=8)
        if not wait_process_gone(forced_shell_pid):
            raise RuntimeError("Forced Agent exit left the task shell alive")
        if not wait_process_gone(forced_child_pid):
            raise RuntimeError("Forced Agent exit left a child process alive")
        print("PASS: TerminateProcess closes the Job Object and kills the task process tree", flush=True)

        wait_for_device(client_env, False, timeout=12)
        print("[7/9] Restart Agent; verify stale task logs are reclaimed", flush=True)
        agent = subprocess.Popen(
            [
                sys.executable,
                "agent.py",
                "--device",
                "device-a",
                "--server",
                "http://127.0.0.1:8765",
                "--root",
                str(WORKSPACE),
                "--log",
                str(agent_log),
            ],
            cwd=DEV,
            env=agent_env,
            creationflags=CREATE_NEW_CONSOLE,
        )
        wait_for_device(client_env, True)
        if any(path.exists() for path in forced_task_dirs):
            raise RuntimeError("New Agent did not clean the dead Agent's task logs")
        print("PASS: New Agent detects dead owner PID and removes stale task logs", flush=True)

        print("[8/9] Verify graceful Ctrl+C cleanup with another live task", flush=True)
        graceful_before_dirs = set(
            Path(tempfile.gettempdir()).glob("chengxu-agent-tasks-*")
        )
        graceful = start_approved_task(agent.pid, task_command, client_env)
        graceful_shell_pid = graceful["pid"]
        graceful_log = wait_for_task_log(
            graceful["task_id"], client_env, "CHILD_PID="
        )
        graceful_child_pid = child_pid_from_log(graceful_log)
        send_ctrl_c(agent.pid)
        try:
            agent_exit = agent.wait(timeout=25)
        except subprocess.TimeoutExpired:
            raise RuntimeError("Agent did not exit after Ctrl+C")
        if agent_exit != 0:
            raise RuntimeError("Agent Ctrl+C exit code was %d" % agent_exit)
        if not wait_process_gone(graceful_shell_pid):
            raise RuntimeError("Graceful Agent shutdown left the task shell alive")
        if not wait_process_gone(graceful_child_pid):
            raise RuntimeError("Graceful Agent shutdown left the task child alive")
        wait_for_device(client_env, False, timeout=10)
        remaining_task_dirs = [
            path
            for path in Path(tempfile.gettempdir()).glob("chengxu-agent-tasks-*")
            if path not in graceful_before_dirs
        ]
        if remaining_task_dirs:
            raise RuntimeError(
                "Graceful Agent shutdown left task logs: "
                + ", ".join(str(path) for path in remaining_task_dirs)
            )
        print("PASS: Ctrl+C disconnects Agent; task tree and logs are cleaned", flush=True)

        print("[9/9] Stop Relay cleanly and verify no test process or port remains", flush=True)
        send_ctrl_c(relay.pid)
        relay.wait(timeout=10)
        print("PASS: Relay handles Ctrl+C and closes", flush=True)

        with socket.socket() as probe:
            probe.settimeout(0.3)
            try:
                probe.connect(("127.0.0.1", 8765))
            except OSError:
                pass
            else:
                raise RuntimeError("Port 8765 is still accepting connections")
        if agent.poll() is None or relay.poll() is None:
            raise RuntimeError("Agent or Relay process remains active")
        print("PASS: Agent/Relay stopped; TCP 8765 is closed", flush=True)
        print("WINDOWS_INTERACTIVE_LIFECYCLE: PASS", flush=True)
    finally:
        if active_client and active_client.poll() is None:
            active_client.kill()
            active_client.wait(timeout=5)
        if agent is not None and agent.poll() is None:
            try:
                send_ctrl_c(agent.pid)
                agent.wait(timeout=10)
            except Exception:
                agent.kill()
                agent.wait(timeout=5)
        if relay is not None and relay.poll() is None:
            try:
                send_ctrl_c(relay.pid)
                relay.wait(timeout=8)
            except Exception:
                relay.terminate()
                try:
                    relay.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    relay.kill()
                    relay.wait(timeout=5)
        try:
            agent_log.unlink(missing_ok=True)
        except (UnboundLocalError, OSError):
            pass


if __name__ == "__main__":
    main()
