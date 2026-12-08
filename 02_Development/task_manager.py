import codecs
import locale
import os
import shutil
import signal
import subprocess
import tempfile
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path


MAX_LOG_BYTES = 64 * 1024 * 1024
DEFAULT_READ_BYTES = 16 * 1024
MAX_READ_BYTES = 64 * 1024
FINAL_OUTPUT_BYTES = 4096
TERMINAL_STATES = {"completed", "failed", "stopped"}


if os.name == "nt":
    import ctypes
    from ctypes import wintypes

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _CREATE_SUSPENDED = 0x00000004
    _CREATE_NEW_PROCESS_GROUP = 0x00000200
    _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
    _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
    _TH32CS_SNAPTHREAD = 0x00000004
    _THREAD_SUSPEND_RESUME = 0x0002
    _PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    _STILL_ACTIVE = 259

    class _BasicLimitInformation(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_longlong),
            ("PerJobUserTimeLimit", ctypes.c_longlong),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class _IoCounters(ctypes.Structure):
        _fields_ = [
            ("ReadOperationCount", ctypes.c_ulonglong),
            ("WriteOperationCount", ctypes.c_ulonglong),
            ("OtherOperationCount", ctypes.c_ulonglong),
            ("ReadTransferCount", ctypes.c_ulonglong),
            ("WriteTransferCount", ctypes.c_ulonglong),
            ("OtherTransferCount", ctypes.c_ulonglong),
        ]

    class _ExtendedLimitInformation(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _BasicLimitInformation),
            ("IoInfo", _IoCounters),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    class _ThreadEntry32(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ThreadID", wintypes.DWORD),
            ("th32OwnerProcessID", wintypes.DWORD),
            ("tpBasePri", wintypes.LONG),
            ("tpDeltaPri", wintypes.LONG),
            ("dwFlags", wintypes.DWORD),
        ]

    _kernel32.CreateJobObjectW.argtypes = [
        wintypes.LPVOID, wintypes.LPCWSTR
    ]
    _kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    _kernel32.SetInformationJobObject.argtypes = [
        wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD
    ]
    _kernel32.SetInformationJobObject.restype = wintypes.BOOL
    _kernel32.AssignProcessToJobObject.argtypes = [
        wintypes.HANDLE, wintypes.HANDLE
    ]
    _kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    _kernel32.CreateToolhelp32Snapshot.argtypes = [
        wintypes.DWORD, wintypes.DWORD
    ]
    _kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    _kernel32.Thread32First.argtypes = [
        wintypes.HANDLE, ctypes.POINTER(_ThreadEntry32)
    ]
    _kernel32.Thread32First.restype = wintypes.BOOL
    _kernel32.Thread32Next.argtypes = [
        wintypes.HANDLE, ctypes.POINTER(_ThreadEntry32)
    ]
    _kernel32.Thread32Next.restype = wintypes.BOOL
    _kernel32.OpenThread.argtypes = [
        wintypes.DWORD, wintypes.BOOL, wintypes.DWORD
    ]
    _kernel32.OpenThread.restype = wintypes.HANDLE
    _kernel32.ResumeThread.argtypes = [wintypes.HANDLE]
    _kernel32.ResumeThread.restype = wintypes.DWORD
    _kernel32.TerminateJobObject.argtypes = [
        wintypes.HANDLE, wintypes.UINT
    ]
    _kernel32.TerminateJobObject.restype = wintypes.BOOL
    _kernel32.OpenProcess.argtypes = [
        wintypes.DWORD, wintypes.BOOL, wintypes.DWORD
    ]
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.GetExitCodeProcess.argtypes = [
        wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)
    ]
    _kernel32.GetExitCodeProcess.restype = wintypes.BOOL
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL


def _win32_check(ok, operation):
    if not ok:
        raise ctypes.WinError(ctypes.get_last_error(), operation)


def _create_windows_job():
    job = _kernel32.CreateJobObjectW(None, None)
    _win32_check(bool(job), "CreateJobObjectW")
    limits = _ExtendedLimitInformation()
    limits.BasicLimitInformation.LimitFlags = (
        _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    )
    try:
        _win32_check(
            _kernel32.SetInformationJobObject(
                job,
                _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
                ctypes.byref(limits),
                ctypes.sizeof(limits),
            ),
            "SetInformationJobObject",
        )
    except Exception:
        _kernel32.CloseHandle(job)
        raise
    return job


def _resume_suspended_process(process):
    snapshot = _kernel32.CreateToolhelp32Snapshot(
        _TH32CS_SNAPTHREAD, 0
    )
    invalid_handle = ctypes.c_void_p(-1).value
    _win32_check(
        snapshot not in (None, invalid_handle),
        "CreateToolhelp32Snapshot",
    )
    thread_id = None
    try:
        entry = _ThreadEntry32()
        entry.dwSize = ctypes.sizeof(entry)
        if _kernel32.Thread32First(snapshot, ctypes.byref(entry)):
            while True:
                if entry.th32OwnerProcessID == process.pid:
                    thread_id = entry.th32ThreadID
                    break
                if not _kernel32.Thread32Next(
                    snapshot, ctypes.byref(entry)
                ):
                    break
    finally:
        _kernel32.CloseHandle(snapshot)

    if thread_id is None:
        raise OSError("Could not locate the suspended process main thread")
    thread = _kernel32.OpenThread(
        _THREAD_SUSPEND_RESUME, False, thread_id
    )
    _win32_check(bool(thread), "OpenThread")
    try:
        previous_count = _kernel32.ResumeThread(thread)
        if previous_count == 0xFFFFFFFF:
            raise ctypes.WinError(
                ctypes.get_last_error(), "ResumeThread"
            )
    finally:
        _kernel32.CloseHandle(thread)


def _start_windows_job_process(command, kwargs):
    job = _create_windows_job()
    process = None
    try:
        kwargs["creationflags"] = (
            _CREATE_NEW_PROCESS_GROUP | _CREATE_SUSPENDED
        )
        process = subprocess.Popen(command, **kwargs)
        _win32_check(
            _kernel32.AssignProcessToJobObject(job, int(process._handle)),
            "AssignProcessToJobObject",
        )
        _resume_suspended_process(process)
        return process, job
    except Exception:
        if process is not None:
            try:
                process.kill()
                process.wait(timeout=5)
            except (OSError, subprocess.SubprocessError):
                pass
        _kernel32.CloseHandle(job)
        raise


def _close_windows_job(job):
    if job:
        _kernel32.CloseHandle(job)


def _terminate_windows_job(job, exit_code=1):
    if not job:
        return False
    return bool(_kernel32.TerminateJobObject(job, exit_code))


def _process_is_running(pid):
    if type(pid) is not int or pid <= 0:
        return False
    if os.name == "nt":
        handle = _kernel32.OpenProcess(
            _PROCESS_QUERY_LIMITED_INFORMATION, False, pid
        )
        if not handle:
            error = ctypes.get_last_error()
            return error not in (87, 1168)
        try:
            exit_code = wintypes.DWORD()
            if not _kernel32.GetExitCodeProcess(
                handle, ctypes.byref(exit_code)
            ):
                return True
            return exit_code.value == _STILL_ACTIVE
        finally:
            _kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except ProcessLookupError:
        return False
    except OSError:
        return True


def _cleanup_stale_task_directories():
    root = Path(tempfile.gettempdir())
    for path in root.glob("chengxu-agent-tasks-*"):
        owner_file = path / "owner.pid"
        if not owner_file.is_file():
            # Legacy task directories did not record an owner PID.
            continue
        try:
            owner_pid = int(owner_file.read_text(encoding="ascii").strip())
        except (OSError, ValueError):
            continue
        if not _process_is_running(owner_pid):
            shutil.rmtree(path, ignore_errors=True)


def _timestamp():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _decode_output(data):
    return data.decode("utf-8", errors="replace")


class BackgroundTaskManager:
    """Manage background processes owned by one Agent instance."""

    def __init__(self):
        _cleanup_stale_task_directories()
        self._lock = threading.RLock()
        self._tasks = {}
        # Allocate disk storage only when the first task is started.
        # Agents that only serve file/MCP operations should not leak temp
        # directories when a test or process is force-terminated.
        self._temporary_logs = None
        self._log_root = None
        self._closed = False
        self._store = None
        self._workspace_root = None
        self._agent_session_id = None
        self._device_id = None

    def attach_store(self, store, workspace_root, agent_session_id, device_id=None):
        with self._lock:
            if self._tasks:
                raise RuntimeError("Cannot attach persistent storage after tasks have started")
            self._store = store
            self._workspace_root = Path(workspace_root).resolve(strict=True)
            self._agent_session_id = agent_session_id
            self._device_id = device_id

    def start(self, command, cwd, project_id=None):
        if not isinstance(command, str) or not command.strip():
            raise ValueError("Command cannot be empty")
        cwd = Path(cwd).resolve(strict=True)
        if not cwd.is_dir():
            raise ValueError("Working directory must be a directory")

        store = self._store
        resolved_project_id = project_id
        if store is not None:
            if not cwd.is_relative_to(self._workspace_root):
                raise ValueError("Working directory is outside the authorized Workspace")
            if project_id is not None:
                project = store.get_project(project_id)
                if project is None or project["status"] != "active":
                    raise ValueError("Unknown or archived project_id")
                project_root = Path(project["root_path"]).resolve(strict=True)
                if not cwd.is_relative_to(project_root):
                    raise ValueError("Working directory is outside the selected project")
            else:
                project = store.find_project_for_path(cwd)
                resolved_project_id = project["id"] if project else None

        with self._lock:
            if self._closed:
                raise RuntimeError("Task manager is closed")
            task_id = uuid.uuid4().hex
            if store is not None:
                self._log_root = store.task_logs_dir
                self._log_root.mkdir(parents=True, exist_ok=True)
            elif self._temporary_logs is None:
                self._temporary_logs = tempfile.TemporaryDirectory(
                    prefix="chengxu-agent-tasks-"
                )
                self._log_root = Path(self._temporary_logs.name)
                (self._log_root / "owner.pid").write_text(
                    str(os.getpid()), encoding="ascii"
                )
            task_dir = self._log_root / task_id
            task_dir.mkdir(parents=True, exist_ok=False)

        stdout_path = task_dir / "stdout.log"
        stderr_path = task_dir / "stderr.log"
        stdout_path.touch()
        stderr_path.touch()
        started_at = _timestamp()
        if store is not None:
            try:
                store.create_task(
                    task_id=task_id,
                    command=command,
                    cwd=cwd,
                    workspace_root=self._workspace_root,
                    stdout_path=stdout_path,
                    stderr_path=stderr_path,
                    agent_session_id=self._agent_session_id,
                    owner_pid=os.getpid(),
                    project_id=resolved_project_id,
                    device_id=self._device_id,
                    started_at=started_at,
                )
            except Exception:
                shutil.rmtree(task_dir, ignore_errors=True)
                raise

        kwargs = {
            "cwd": str(cwd),
            "shell": True,
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "bufsize": 0,
        }
        job_handle = None
        try:
            if os.name == "nt":
                process, job_handle = _start_windows_job_process(
                    command, kwargs
                )
            else:
                kwargs["start_new_session"] = True
                process = subprocess.Popen(command, **kwargs)
        except Exception as exc:
            shutil.rmtree(task_dir, ignore_errors=True)
            if store is not None:
                store.update_task(
                    task_id,
                    status="failed",
                    finished_at=_timestamp(),
                    failure_reason=type(exc).__name__ + ": " + str(exc)[:1000],
                    duration_ms=0,
                )
                store.record_task_evidence(task_id)
            raise

        record = {
            "task_id": task_id,
            "project_id": resolved_project_id,
            "pid": process.pid,
            "command": command,
            "cwd": str(cwd),
            "process": process,
            "job_handle": job_handle,
            "job_managed": job_handle is not None,
            "started_at": started_at,
            "started_monotonic": time.monotonic(),
            "finished_at": None,
            "duration_seconds": None,
            "status": "running",
            "exit_code": None,
            "stop_requested": False,
            "stdout_path": stdout_path,
            "stderr_path": stderr_path,
            "stdout_truncated": False,
            "stderr_truncated": False,
            "stdout_bytes": 0,
            "stderr_bytes": 0,
            "reader_threads": [],
            "monitor_thread": None,
        }
        if store is not None:
            store.update_task(
                task_id,
                status="running",
                pid=process.pid,
                started_at=started_at,
                metadata_json={"workspace_root": str(self._workspace_root), "job_managed": record["job_managed"]},
            )

        readers = [
            threading.Thread(
                target=self._drain_stream,
                args=(record, "stdout", process.stdout),
                name="chengxu-stdout-" + task_id[:8],
                daemon=True,
            ),
            threading.Thread(
                target=self._drain_stream,
                args=(record, "stderr", process.stderr),
                name="chengxu-stderr-" + task_id[:8],
                daemon=True,
            ),
        ]
        record["reader_threads"] = readers
        monitor = threading.Thread(
            target=self._monitor,
            args=(record,),
            name="chengxu-task-" + task_id[:8],
            daemon=True,
        )
        record["monitor_thread"] = monitor

        with self._lock:
            self._tasks[task_id] = record

        for reader in readers:
            reader.start()
        monitor.start()
        return {"ok": True, **self._snapshot(record)}

    def _drain_stream(self, record, stream_name, pipe):
        path = record[stream_name + "_path"]
        bytes_key = stream_name + "_bytes"
        truncated_key = stream_name + "_truncated"
        encoding = os.environ.get("DC_TASK_OUTPUT_ENCODING") or locale.getpreferredencoding(False) or "utf-8"
        decoder = codecs.getincrementaldecoder(encoding)(errors="replace")
        written = 0

        def append_utf8(log_file, data):
            nonlocal written
            if not data:
                return
            remaining = MAX_LOG_BYTES - written
            end = min(len(data), max(remaining, 0))
            if end < len(data):
                while (
                    end > 0
                    and end < len(data)
                    and data[end] & 0xC0 == 0x80
                ):
                    end -= 1
            kept = data[:end]
            if kept:
                log_file.write(kept)
                log_file.flush()
                written += len(kept)
            if len(kept) < len(data):
                with self._lock:
                    record[truncated_key] = True

        try:
            with path.open("ab") as log_file:
                while True:
                    chunk = pipe.read(8192)
                    if not chunk:
                        final_text = decoder.decode(b"", final=True)
                        append_utf8(log_file, final_text.encode("utf-8"))
                        break
                    text = decoder.decode(chunk, final=False)
                    append_utf8(log_file, text.encode("utf-8"))
        except OSError as exc:
            with self._lock:
                record[stream_name + "_error"] = str(exc)
        finally:
            try:
                pipe.close()
            except OSError:
                pass
            with self._lock:
                record[bytes_key] = written

    def _close_job(self, record):
        with self._lock:
            job_handle = record.get("job_handle")
            record["job_handle"] = None
        if job_handle:
            _close_windows_job(job_handle)

    def _monitor(self, record):
        process = record["process"]
        exit_code = process.wait()
        # Closing a KILL_ON_JOB_CLOSE job also cleans up descendants that
        # outlive the command shell, and protects forced Agent termination.
        if os.name == "nt":
            self._close_job(record)
        for reader in record["reader_threads"]:
            reader.join(timeout=10)

        with self._lock:
            record["exit_code"] = exit_code
            record["finished_at"] = _timestamp()
            record["duration_seconds"] = round(
                max(0.0, time.monotonic() - record["started_monotonic"]), 3
            )
            if record["stop_requested"]:
                record["status"] = "stopped"
            elif exit_code == 0:
                record["status"] = "completed"
            else:
                record["status"] = "failed"

            final_status = record["status"]
            finished_at = record["finished_at"]
            duration_ms = int(round(record["duration_seconds"] * 1000))
            stdout_bytes = self._file_size(record["stdout_path"])
            stderr_bytes = self._file_size(record["stderr_path"])
            failure_reason = (
                "Process exited with code " + str(exit_code)
                if final_status == "failed" else None
            )

        if self._store is not None:
            try:
                self._store.update_task(
                    record["task_id"],
                    status=final_status,
                    exit_code=exit_code,
                    finished_at=finished_at,
                    duration_ms=duration_ms,
                    stdout_bytes=stdout_bytes,
                    stderr_bytes=stderr_bytes,
                    stdout_truncated=record["stdout_truncated"],
                    stderr_truncated=record["stderr_truncated"],
                    failure_reason=failure_reason,
                )
                self._store.record_task_evidence(record["task_id"])
            except Exception:
                # Runtime task completion must not be lost if metadata storage fails.
                pass

    def _get_record(self, task_id):
        if not isinstance(task_id, str) or len(task_id) != 32:
            raise ValueError("Invalid task_id")
        if any(char not in "0123456789abcdef" for char in task_id):
            raise ValueError("Invalid task_id")
        with self._lock:
            record = self._tasks.get(task_id)
        if record is None:
            raise ValueError("Unknown task_id")
        return record

    def _file_size(self, path):
        try:
            return path.stat().st_size
        except OSError:
            return 0

    def _align_utf8_start(self, path, offset, total_bytes):
        start = min(offset, total_bytes)
        if start <= 0 or start >= total_bytes:
            return start
        with path.open("rb") as stream:
            stream.seek(start)
            while start < total_bytes:
                value = stream.read(1)
                if not value or value[0] & 0xC0 != 0x80:
                    break
                start += 1
        return start

    def _read_tail(self, path, max_bytes=FINAL_OUTPUT_BYTES):
        size = self._file_size(path)
        start = self._align_utf8_start(
            path, max(0, size - max_bytes), size
        )
        with path.open("rb") as stream:
            stream.seek(start)
            data = stream.read(max_bytes + 4)
        end = min(max_bytes, len(data))
        if end < len(data) and data[end] & 0xC0 == 0x80:
            while end > 0 and data[end] & 0xC0 == 0x80:
                end -= 1
            if end == 0 and data:
                end = 1
                while end < len(data) and data[end] & 0xC0 == 0x80:
                    end += 1
        return _decode_output(data[:end])

    def _snapshot(self, record):
        process = record["process"]
        duration = record["duration_seconds"]
        if duration is None:
            duration = max(
                0.0, time.monotonic() - record["started_monotonic"]
            )
        return {
            "task_id": record["task_id"],
            "project_id": record.get("project_id"),
            "pid": record["pid"],
            "command": (
                self._store.redact_command(record["command"])
                if self._store is not None else record["command"]
            ),
            "command_redacted": (
                self._store.redact_command(record["command"])
                if self._store is not None else record["command"]
            ),
            "status": record["status"],
            "started_at": record["started_at"],
            "finished_at": record["finished_at"],
            "cwd": record["cwd"],
            "exit_code": record["exit_code"],
            "duration_seconds": round(duration, 3),
            "stdout_bytes": self._file_size(record["stdout_path"]),
            "stderr_bytes": self._file_size(record["stderr_path"]),
            "stdout_truncated": record["stdout_truncated"],
            "stderr_truncated": record["stderr_truncated"],
            "process_running": process.poll() is None,
            "job_managed": record["job_managed"],
            "persistent": self._store is not None,
        }

    def _history_snapshot(self, row):
        metadata = row.get("metadata", {})
        workspace_root = metadata.get("workspace_root")
        cwd_relpath = row.get("cwd_relpath") or "."
        cwd = (
            str(Path(workspace_root) / Path(cwd_relpath))
            if workspace_root else cwd_relpath
        )
        duration_ms = row.get("duration_ms")
        duration_seconds = (
            round(duration_ms / 1000.0, 3)
            if isinstance(duration_ms, int) else None
        )
        pid = row.get("pid")
        return {
            "task_id": row["id"],
            "project_id": row.get("project_id"),
            "pid": pid,
            "command": row.get("command_redacted") or "[command unavailable]",
            "command_redacted": row.get("command_redacted"),
            "status": row["status"],
            "started_at": row.get("started_at"),
            "finished_at": row.get("finished_at"),
            "cwd": cwd,
            "cwd_relpath": cwd_relpath,
            "exit_code": row.get("exit_code"),
            "duration_seconds": duration_seconds,
            "stdout_bytes": row.get("stdout_bytes") or 0,
            "stderr_bytes": row.get("stderr_bytes") or 0,
            "stdout_truncated": bool(row.get("stdout_truncated")),
            "stderr_truncated": bool(row.get("stderr_truncated")),
            "process_running": (
                row["status"] in ("starting", "running", "stopping")
                and self._store._pid_is_alive(pid)
            ),
            "job_managed": bool(metadata.get("job_managed", False)),
            "persistent": True,
            "failure_reason": row.get("failure_reason"),
        }

    def list_tasks(self, project_id=None, max_results=100):
        if type(max_results) is not int or not 1 <= max_results <= 200:
            raise ValueError("max_results must be between 1 and 200")
        with self._lock:
            records = sorted(
                self._tasks.values(),
                key=lambda item: item["started_monotonic"],
                reverse=True,
            )
            live = [
                self._snapshot(record)
                for record in records
                if project_id is None or record.get("project_id") == project_id
            ]
        if self._store is None:
            return live[:max_results]

        persisted = self._store.list_tasks(
            workspace_root=self._workspace_root,
            project_id=project_id,
            max_results=200,
        )
        merged = {
            row["id"]: self._history_snapshot(row)
            for row in persisted
        }
        for item in live:
            merged[item["task_id"]] = item
        result = sorted(
            merged.values(),
            key=lambda item: item.get("started_at") or "",
            reverse=True,
        )
        return result[:max_results]

    def get_status(self, task_id):
        try:
            record = self._get_record(task_id)
        except ValueError:
            if self._store is None:
                raise
            row = self._store.get_task(task_id, workspace_root=self._workspace_root)
            if row is None:
                raise
            result = self._history_snapshot(row)
            result["final_output"] = {
                "stdout": self._read_tail(Path(row["stdout_path"])),
                "stderr": self._read_tail(Path(row["stderr_path"])),
            }
            return {"ok": True, **result, "persistent": True}

        result = self._snapshot(record)
        result["final_output"] = {
            "stdout": self._read_tail(record["stdout_path"]),
            "stderr": self._read_tail(record["stderr_path"]),
        }
        return {"ok": True, **result}

    def _read_one_stream(self, record, stream_name, offset, max_bytes, tail):
        path = record[stream_name + "_path"]
        total_bytes = self._file_size(path)
        if tail:
            start = max(0, total_bytes - max_bytes)
        else:
            if offset > total_bytes:
                raise ValueError("Log offset exceeds current log size")
            start = offset

        start = self._align_utf8_start(path, start, total_bytes)
        with path.open("rb") as stream:
            stream.seek(start)
            data = stream.read(max_bytes + 4)

        end = min(max_bytes, len(data))
        if end < len(data) and data[end] & 0xC0 == 0x80:
            while end > 0 and data[end] & 0xC0 == 0x80:
                end -= 1
            if end == 0 and data:
                end = 1
                while end < len(data) and data[end] & 0xC0 == 0x80:
                    end += 1
        safe_data = data[:end]

        return {
            "text": _decode_output(safe_data),
            "offset": start,
            "next_offset": start + len(safe_data),
            "total_bytes": total_bytes,
            "truncated": record[stream_name + "_truncated"],
        }

    def read_logs(
        self,
        task_id,
        stream="both",
        offset=0,
        max_bytes=DEFAULT_READ_BYTES,
        tail=False,
    ):
        try:
            record = self._get_record(task_id)
        except ValueError:
            if self._store is None:
                raise
            row = self._store.get_task(task_id, workspace_root=self._workspace_root)
            if row is None:
                raise
            record = {
                "task_id": task_id,
                "stdout_path": Path(row["stdout_path"]),
                "stderr_path": Path(row["stderr_path"]),
                "stdout_truncated": bool(row.get("stdout_truncated")),
                "stderr_truncated": bool(row.get("stderr_truncated")),
            }
        if stream not in ("stdout", "stderr", "both"):
            raise ValueError("stream must be stdout, stderr, or both")
        if type(offset) is not int or offset < 0:
            raise ValueError("offset must be a non-negative integer")
        if type(max_bytes) is not int or not 1 <= max_bytes <= MAX_READ_BYTES:
            raise ValueError("max_bytes must be between 1 and 65536")
        if type(tail) is not bool:
            raise ValueError("tail must be a boolean")

        names = ("stdout", "stderr") if stream == "both" else (stream,)
        result = {
            name: self._read_one_stream(
                record, name, offset, max_bytes, tail
            )
            for name in names
        }
        return {"ok": True, "task_id": task_id, "streams": result}

    def stop(self, task_id):
        try:
            record = self._get_record(task_id)
        except ValueError:
            if self._store is None:
                raise
            row = self._store.get_task(task_id, workspace_root=self._workspace_root)
            if row is None:
                raise
            snapshot = self._history_snapshot(row)
            if row["status"] in TERMINAL_STATES or row["status"] == "interrupted":
                return {"ok": True, "stopped": False, **snapshot}
            return {
                "ok": False,
                "stopped": False,
                **snapshot,
                "error": "Task is not owned by this Agent process",
            }
        process = record["process"]

        with self._lock:
            if record["status"] in TERMINAL_STATES:
                return {
                    "ok": True,
                    "stopped": False,
                    **self._snapshot(record),
                }
            record["stop_requested"] = True
            record["status"] = "stopping"

        if self._store is not None:
            try:
                self._store.update_task(task_id, status="stopping")
            except Exception:
                pass

        if process.poll() is None:
            if os.name == "nt":
                with self._lock:
                    job_handle = record.get("job_handle")
                try:
                    terminated = _terminate_windows_job(
                        job_handle, exit_code=1
                    )
                    if not terminated and process.poll() is None:
                        subprocess.run(
                            [
                                "taskkill",
                                "/PID",
                                str(process.pid),
                                "/T",
                                "/F",
                            ],
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.PIPE,
                            timeout=10,
                            check=False,
                            creationflags=getattr(
                                subprocess, "CREATE_NO_WINDOW", 0
                            ),
                        )
                except (OSError, subprocess.SubprocessError):
                    if process.poll() is None:
                        process.kill()
            else:
                try:
                    os.killpg(process.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass

            try:
                process.wait(timeout=8)
            except subprocess.TimeoutExpired:
                if os.name == "nt":
                    process.kill()
                else:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                process.wait(timeout=5)

        monitor = record["monitor_thread"]
        if monitor and monitor is not threading.current_thread():
            monitor.join(timeout=5)

        with self._lock:
            stopped = record["status"] == "stopped"
            return {
                "ok": process.poll() is not None,
                "stopped": stopped,
                **self._snapshot(record),
            }

    def close(self):
        with self._lock:
            if self._closed:
                return
            self._closed = True
            active_ids = [
                task_id
                for task_id, record in self._tasks.items()
                if record["status"] not in TERMINAL_STATES
            ]

        for task_id in active_ids:
            try:
                self.stop(task_id)
            except (OSError, ValueError, subprocess.SubprocessError):
                pass

        for record in list(self._tasks.values()):
            monitor = record["monitor_thread"]
            if monitor and monitor is not threading.current_thread():
                monitor.join(timeout=5)

        # Persistent task logs belong to WorkstationStore and survive Agent shutdown.
        # Only the legacy in-memory mode owns a TemporaryDirectory.
        temporary_logs = self._temporary_logs
        if temporary_logs is not None:
            temporary_logs.cleanup()
            self._temporary_logs = None
            self._log_root = None
