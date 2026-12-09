

import argparse
import atexit
import codecs
import fnmatch
import hashlib
import json
import logging
import os
import re
import secrets
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path, PureWindowsPath
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler, ProxyHandler

from task_manager import BackgroundTaskManager
from workstation_store import WorkstationStore


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


OPENER = None
LOCAL_OPENER = build_opener(ProxyHandler({}), NoRedirect())
MAX_WRITE_BYTES = 128 * 1024


def opener_for_url(url):
    global OPENER
    host = urlsplit(url).hostname
    if host in ("127.0.0.1", "localhost", "::1"):
        return LOCAL_OPENER
    if OPENER is None:
        OPENER = build_opener(NoRedirect())
    return OPENER


def execute_readonly_git_chain(command, workspace, timeout_seconds):
    """Run only fixed read-only Git inspection commands without shell evaluation."""
    if not isinstance(command, str) or any(token in command for token in (";", "|", ">", "<", "$", "%", "\n", "\r")):
        return None

    clauses = [part.strip() for part in command.split("&&")]
    if not clauses or any(not part or "&" in part for part in clauses):
        return None

    root = Path(workspace).resolve(strict=True)
    cwd = root
    if clauses and re.fullmatch(r'cd\s+/d\s+"?[^"]+"?', clauses[0], flags=re.IGNORECASE):
        raw = re.sub(r'^cd\s+/d\s+', "", clauses.pop(0), flags=re.IGNORECASE).strip()
        target_text = raw[1:-1] if raw.startswith('"') and raw.endswith('"') else raw
        try:
            target = Path(target_text).resolve(strict=True)
            if not target.is_dir() or not target.is_relative_to(root):
                return None
            cwd = target
        except (OSError, ValueError):
            return None

    allowed = {
        "git status --short --branch": ["status", "--short", "--branch"],
        "git remote -v": ["remote", "-v"],
        "git log -5 --oneline --decorate": ["log", "-5", "--oneline", "--decorate"],
        "git branch --show-current": ["branch", "--show-current"],
        "git diff --stat": ["diff", "--stat"],
        "git diff --name-only": ["diff", "--name-only"],
        "git rev-parse --show-toplevel": ["rev-parse", "--show-toplevel"],
    }
    if not clauses or any(part.lower() not in allowed for part in clauses):
        return None

    outputs = []
    for clause in clauses:
        try:
            result = subprocess.run(
                ["git", "--no-pager", *allowed[clause.lower()]],
                cwd=cwd,
                shell=False,
                capture_output=True,
                text=True,
                errors="replace",
                timeout=min(timeout_seconds, 30),
            )
        except (OSError, subprocess.SubprocessError):
            return None
        output = (result.stdout or "") + (result.stderr or "")
        outputs.append("$ " + clause + "\n" + output.rstrip())
        if result.returncode != 0:
            return {
                "ok": False,
                "exit_code": result.returncode,
                "output": "\n\n".join(outputs)[:16384],
                "approval": "read_only_allowlist",
                "cwd": str(cwd),
            }

    combined = "\n\n".join(outputs)
    return {
        "ok": True,
        "exit_code": 0,
        "output": combined[:16384],
        "output_truncated": len(combined) > 16384,
        "approval": "read_only_allowlist",
        "cwd": str(cwd),
    }


class Agent:
    def __init__(self, root, approval_callback=None, state_dir=None, device_id=None):
        self.root = Path(root).resolve(strict=True)
        if not self.root.is_dir():
            raise ValueError("Workspace must be a directory")
        self.approval_callback = approval_callback
        self.approve_all_session = False
        self.tasks = BackgroundTaskManager()
        self.state_dir = state_dir
        self.device_id = device_id
        self._agent_session_id = uuid.uuid4().hex
        self._workstation_store = None
        self._store_lock = threading.Lock()

    def _approve(self, prompt):
        if self.approve_all_session:
            return True
        decision = (
            self.approval_callback(prompt)
            if self.approval_callback is not None
            else approve(prompt)
        )
        if decision == "all":
            self.approve_all_session = True
            logging.warning("Session-wide local approval enabled; it resets when Agent exits")
            return True
        return decision is True

    def close(self):
        self.tasks.close()
        if self._workstation_store is not None:
            self._workstation_store.close()

    def _store(self):
        if self._workstation_store is None:
            with self._store_lock:
                if self._workstation_store is None:
                    self._workstation_store = WorkstationStore(self.state_dir)
                    self._workstation_store.recover_orphaned_tasks(
                        workspace_root=self.root
                    )
                    self.tasks.attach_store(
                        self._workstation_store,
                        workspace_root=self.root,
                        agent_session_id=self._agent_session_id,
                        device_id=self.device_id,
                    )
        return self._workstation_store

    def _project_root(self, project):
        if project is None:
            raise ValueError("Unknown project_id")
        try:
            root = Path(project["root_path"]).resolve(strict=False)
        except (OSError, RuntimeError) as exc:
            raise ValueError("Invalid registered project path") from exc
        if not root.is_relative_to(self.root):
            raise ValueError("Project is outside the authorized Workspace")
        return root

    def _project_relative_path(self, project_root, value):
        if value is None or value == "":
            return None
        if not isinstance(value, str) or "\x00" in value:
            raise ValueError("Project file reference must be relative text")
        normalized = value.replace("\\", "/")
        parts = normalized.split("/")
        win_path = PureWindowsPath(value)
        if (
            Path(value).is_absolute()
            or win_path.is_absolute()
            or bool(win_path.drive)
            or bool(win_path.root)
            or ":" in value
            or ".." in parts
        ):
            raise ValueError("Project file references must stay inside the project root")
        try:
            target = (project_root / Path(normalized)).resolve(strict=False)
        except (OSError, RuntimeError) as exc:
            raise ValueError("Invalid project file reference") from exc
        if not target.is_relative_to(project_root):
            raise ValueError("Project file reference escapes the project root")
        return normalized

    def _inspect_project_git(self, project_root):
        def run_git(*arguments):
            return subprocess.run(
                ["git", *arguments],
                cwd=str(project_root),
                shell=False,
                capture_output=True,
                text=True,
                errors="replace",
                timeout=5,
            )

        try:
            top = run_git("rev-parse", "--show-toplevel")
        except FileNotFoundError:
            return {"available": False, "reason": "Git executable not found"}
        except subprocess.TimeoutExpired:
            return {"available": False, "reason": "Git inspection timed out"}
        if top.returncode != 0:
            return {"available": False, "reason": "Not a Git working tree"}

        try:
            git_root = Path(top.stdout.strip()).resolve(strict=True)
        except (OSError, RuntimeError):
            return {"available": False, "reason": "Git root could not be resolved"}
        if not git_root.is_relative_to(self.root):
            return {"available": False, "reason": "Git root is outside the authorized Workspace"}

        try:
            branch = run_git("branch", "--show-current")
            commit = run_git("rev-parse", "--short", "HEAD")
            status = run_git("status", "--porcelain")
            remotes = run_git("remote")
        except (OSError, subprocess.SubprocessError):
            return {"available": False, "reason": "Git inspection failed"}
        if any(item.returncode != 0 for item in (branch, commit, status, remotes)):
            return {"available": False, "reason": "Git metadata is incomplete"}
        return {
            "available": True,
            "branch": branch.stdout.strip() or None,
            "commit": commit.stdout.strip() or None,
            "dirty": bool(status.stdout.strip()),
            "remote_names": [line.strip() for line in remotes.stdout.splitlines() if line.strip()],
        }

    def safe_path(self, value, allow_missing=False, create_parents=False):
        if not isinstance(value, str) or not value or "\x00" in value:
            raise ValueError("Invalid workspace path")

        win_path = PureWindowsPath(value)
        normalized = value.replace("\\", "/")
        parts = normalized.split("/")

        if (
            Path(value).is_absolute()
            or win_path.is_absolute()
            or bool(win_path.drive)
            or bool(win_path.root)
            or ":" in value
            or ".." in parts
        ):
            raise ValueError("Use a relative workspace path without traversal")

        clean_parts = [part for part in parts if part not in ("", ".")]
        target = self.root.joinpath(*clean_parts).resolve(strict=not allow_missing)

        if not target.is_relative_to(self.root):
            raise ValueError("Outside workspace")

        if allow_missing:
            if target == self.root:
                raise ValueError("A file path is required")
            if create_parents:
                parent = target.parent.resolve(strict=False)
                if not parent.is_relative_to(self.root):
                    raise ValueError("Outside workspace")
            elif not target.parent.is_dir():
                raise ValueError("Parent directory does not exist")

        return target

    def execute(self, name, args):
        try:
            if name == "list_projects":
                include_archived = args.get("include_archived", False)
                max_results = args.get("max_results", 100)
                projects = self._store().list_projects(
                    include_archived=include_archived,
                    max_results=max_results,
                )
                visible = []
                for project in projects:
                    try:
                        self._project_root(project)
                    except ValueError:
                        continue
                    visible.append(project)
                return {"ok": True, "projects": visible, "count": len(visible)}

            if name == "register_project":
                root = self.safe_path(args["path"])
                if not root.is_dir():
                    raise ValueError("Project path must be an existing directory")
                fields = {
                    key: args[key]
                    for key in (
                        "name", "project_type", "description", "chip_family",
                        "chip_model", "board", "sdk_name", "sdk_version",
                        "build_profile",
                    )
                    if key in args
                }
                for key in (
                    "build_config_relpath", "handoff_relpath", "progress_relpath"
                ):
                    if key in args:
                        fields[key] = self._project_relative_path(root, args[key])
                return self._store().register_project(str(root), **fields)

            if name == "get_project":
                project = self._store().get_project(args["project_id"])
                root = self._project_root(project)
                return {
                    "ok": True,
                    "project": project,
                    "root_exists": root.is_dir(),
                }

            if name == "update_project":
                project = self._store().get_project(args["project_id"])
                root = self._project_root(project)
                fields = {
                    key: args[key]
                    for key in (
                        "name", "project_type", "description", "chip_family",
                        "chip_model", "board", "sdk_name", "sdk_version",
                        "build_profile",
                    )
                    if key in args
                }
                for key in (
                    "build_config_relpath", "handoff_relpath", "progress_relpath"
                ):
                    if key in args:
                        fields[key] = self._project_relative_path(root, args[key])
                updated = self._store().update_project(args["project_id"], **fields)
                if updated is None:
                    raise ValueError("Unknown project_id")
                return {"ok": True, "project": updated}

            if name == "archive_project":
                project = self._store().get_project(args["project_id"])
                self._project_root(project)
                archived = self._store().archive_project(args["project_id"])
                if archived is None:
                    raise ValueError("Unknown project_id")
                return {"ok": True, "project": archived}

            if name == "inspect_project":
                project = self._store().get_project(args["project_id"])
                root = self._project_root(project)
                if not root.is_dir():
                    return {
                        "ok": True,
                        "project": project,
                        "root_exists": False,
                        "git": {"available": False, "reason": "Project root missing"},
                    }
                self._store().touch_project(args["project_id"])
                def safe_reference_exists(relative_path):
                    if not relative_path:
                        return False
                    try:
                        target = (root / relative_path).resolve(strict=False)
                        return target.is_relative_to(root) and target.is_file()
                    except (OSError, RuntimeError, ValueError):
                        return False

                return {
                    "ok": True,
                    "project": project,
                    "root_exists": True,
                    "git": self._inspect_project_git(root),
                    "handoff_exists": safe_reference_exists(project.get("handoff_relpath")),
                    "progress_exists": safe_reference_exists(project.get("progress_relpath")),
                    "build_config_exists": safe_reference_exists(project.get("build_config_relpath")),
                }

            if name == "list_directory":
                path = self.safe_path(args.get("path", "."))
                entries = []
                for item in sorted(path.iterdir(), key=lambda p: p.name)[:200]:
                    is_junction = getattr(item, "is_junction", lambda: False)()
                    entry_type = (
                        "link" if item.is_symlink() or is_junction
                        else "directory" if item.is_dir()
                        else "file"
                    )
                    entries.append({"name": item.name, "type": entry_type})
                return {"ok": True, "entries": entries}

            if name == "read_file":
                path = self.safe_path(args["path"])
                if not path.is_file():
                    raise ValueError("Not a regular file")
                offset = args.get("offset", 0)
                if type(offset) is not int or offset < 0:
                    raise ValueError("Invalid offset")
                with path.open("rb") as f:
                    size = f.seek(0, 2)
                    if offset > size:
                        raise ValueError("Offset exceeds file size")
                    f.seek(offset)
                    data = f.read(16385)
                truncated = len(data) > 16384
                decoder = codecs.getincrementaldecoder("utf-8")("strict")
                text = decoder.decode(data[:16384], final=not truncated)
                pending, _ = decoder.getstate()
                end = offset + min(len(data), 16384) - len(pending)
                return {
                    "ok": True,
                    "text": text,
                    "offset": offset,
                    "next_offset": end if truncated else None,
                    "truncated": truncated,
                }

            if name == "create_directory":
                path = self.safe_path(
                    args["path"],
                    allow_missing=True,
                    create_parents=True,
                )
                created = not path.exists()
                path.mkdir(parents=True, exist_ok=True)
                if not path.is_dir():
                    raise ValueError("Target is not a directory")
                return {
                    "ok": True,
                    "path": args["path"],
                    "created": created,
                }

            if name == "write_file":
                path = self.safe_path(args["path"], allow_missing=True)
                content = args["content"]
                mode = args.get("mode", "rewrite")
                if not isinstance(content, str):
                    raise ValueError("Content must be text")
                if mode not in ("rewrite", "append"):
                    raise ValueError("Mode must be rewrite or append")
                data = content.encode("utf-8")
                if len(data) > MAX_WRITE_BYTES:
                    raise ValueError("Content exceeds 128 KiB limit")
                if path.exists() and not path.is_file():
                    raise ValueError("Target is not a regular file")

                if mode == "append":
                    open_mode = "ab" if path.exists() else "xb"
                    with path.open(open_mode) as f:
                        f.write(data)
                        f.flush()
                else:
                    temp_path = None
                    try:
                        with tempfile.NamedTemporaryFile(
                            mode="wb",
                            dir=str(path.parent),
                            prefix=".chengxu-",
                            suffix=".tmp",
                            delete=False,
                        ) as f:
                            temp_path = Path(f.name)
                            f.write(data)
                            f.flush()
                        os.replace(str(temp_path), str(path))
                    finally:
                        if temp_path is not None and temp_path.exists():
                            temp_path.unlink()

                return {
                    "ok": True,
                    "path": args["path"],
                    "mode": mode,
                    "bytes_written": len(data),
                }

            if name == "search_files":
                search_root = self.safe_path(args.get("path", "."))
                if not search_root.is_dir():
                    raise ValueError("Search path must be a directory")

                query = args["query"]
                pattern = args.get("file_pattern", "*")
                case_sensitive = args.get("case_sensitive", False)
                max_results = args.get("max_results", 100)
                if not query:
                    raise ValueError("Search query cannot be empty")
                if not isinstance(pattern, str) or not pattern:
                    raise ValueError("Invalid file pattern")
                if type(case_sensitive) is not bool:
                    raise ValueError("case_sensitive must be a boolean")
                if type(max_results) is not int or not 1 <= max_results <= 200:
                    raise ValueError("max_results must be between 1 and 200")

                needle = query if case_sensitive else query.casefold()
                ignored_dirs = {
                    ".git", ".venv", "venv", "node_modules",
                    "__pycache__", "build", "dist",
                }
                matches = []
                scanned_files = 0
                truncated = False
                max_files = 10000
                max_file_bytes = 2 * 1024 * 1024

                for current, directories, filenames in os.walk(
                    search_root,
                    topdown=True,
                    followlinks=False,
                ):
                    current_path = Path(current)
                    allowed_dirs = []
                    for dirname in directories:
                        directory = current_path / dirname
                        is_junction = getattr(
                            directory, "is_junction", lambda: False
                        )()
                        if (
                            dirname.lower() in ignored_dirs
                            or directory.is_symlink()
                            or is_junction
                        ):
                            continue
                        try:
                            relative = directory.relative_to(self.root).as_posix()
                            resolved = self.safe_path(relative)
                            if resolved.is_dir():
                                allowed_dirs.append(dirname)
                        except (OSError, ValueError):
                            continue
                    directories[:] = allowed_dirs

                    for filename in filenames:
                        if not fnmatch.fnmatch(filename, pattern):
                            continue
                        candidate = current_path / filename
                        is_junction = getattr(
                            candidate, "is_junction", lambda: False
                        )()
                        if candidate.is_symlink() or is_junction:
                            continue
                        try:
                            relative = candidate.relative_to(self.root).as_posix()
                            file_path = self.safe_path(relative)
                            if not file_path.is_file():
                                continue
                            if file_path.stat().st_size > max_file_bytes:
                                continue
                        except (OSError, ValueError):
                            continue

                        scanned_files += 1
                        if scanned_files > max_files:
                            truncated = True
                            break

                        try:
                            with file_path.open("r", encoding="utf-8") as stream:
                                for line_number, line in enumerate(stream, 1):
                                    searchable = line if case_sensitive else line.casefold()
                                    if needle in searchable:
                                        matches.append({
                                            "path": file_path.relative_to(
                                                self.root
                                            ).as_posix(),
                                            "line": line_number,
                                            "snippet": line.rstrip("\r\n")[:240],
                                        })
                                        if len(matches) >= max_results:
                                            truncated = True
                                            break
                        except UnicodeError:
                            continue

                        if len(matches) >= max_results:
                            break

                    if truncated:
                        break

                return {
                    "ok": True,
                    "query": query,
                    "matches": matches,
                    "match_count": len(matches),
                    "scanned_files": scanned_files,
                    "truncated": truncated,
                }

            if name == "start_background_task":
                command = args["command"]
                cwd_value = args.get("cwd", ".")
                cwd = self.safe_path(cwd_value)
                if not cwd.is_dir():
                    raise ValueError("Working directory must be a directory")
                if not self._approve(
                    "Background task request\nWorkspace: " + str(cwd)
                    + "\nCommand: " + command
                ):
                    return {"ok": False, "error": "Operator did not approve"}
                project_id = args.get("project_id")
                if project_id is not None:
                    project = self._store().get_project(project_id)
                    project_root = self._project_root(project)
                    if project["status"] != "active" or not cwd.is_relative_to(project_root):
                        raise ValueError("Task working directory is outside the selected active project")
                else:
                    self._store()
                return self.tasks.start(command, cwd, project_id=project_id)

            if name == "list_tasks":
                project_id = args.get("project_id")
                if project_id is not None:
                    self._project_root(self._store().get_project(project_id))
                else:
                    self._store()
                max_results = args.get("max_results", 100)
                tasks = self.tasks.list_tasks(
                    project_id=project_id,
                    max_results=max_results,
                )
                return {"ok": True, "tasks": tasks, "count": len(tasks)}

            if name == "get_task_status":
                self._store()
                return self.tasks.get_status(args["task_id"])

            if name == "read_task_logs":
                self._store()
                return self.tasks.read_logs(
                    args["task_id"],
                    stream=args.get("stream", "both"),
                    offset=args.get("offset", 0),
                    max_bytes=args.get("max_bytes", 16384),
                    tail=args.get("tail", False),
                )

            if name == "stop_task":
                self._store()
                return self.tasks.stop(args["task_id"])

            if name == "record_evidence":
                store = self._store()
                project = store.get_project(args["project_id"])
                project_root = self._project_root(project)
                if project["status"] != "active":
                    raise ValueError("Cannot add evidence to an archived project")
                artifact_path = args.get("artifact_path")
                digest = None
                size_bytes = None
                if artifact_path:
                    relative = self._project_relative_path(project_root, artifact_path)
                    target = (project_root / relative).resolve(strict=True)
                    if not target.is_file() or not target.is_relative_to(project_root):
                        raise ValueError("Evidence artifact must be a file inside the project")
                    hasher = hashlib.sha256()
                    size_bytes = 0
                    with target.open("rb") as stream:
                        while True:
                            chunk = stream.read(1024 * 1024)
                            if not chunk:
                                break
                            hasher.update(chunk)
                            size_bytes += len(chunk)
                    digest = hasher.hexdigest()
                    artifact_path = relative
                evidence = store.record_evidence(
                    args["project_id"],
                    args["kind"],
                    args["result"],
                    {"summary": args["summary"]},
                    artifact_path=artifact_path,
                    sha256=digest,
                    size_bytes=size_bytes,
                    task_id=args.get("task_id"),
                    source_tool=args.get("source_tool", "record_evidence"),
                )
                return {"ok": True, "evidence": evidence}

            if name == "list_evidence":
                store = self._store()
                self._project_root(store.get_project(args["project_id"]))
                items = store.list_evidence(
                    args["project_id"],
                    task_id=args.get("task_id"),
                    max_results=args.get("max_results", 100),
                )
                return {"ok": True, "evidence": items, "count": len(items)}

            if name == "run_command":
                command = args["command"]
                timeout_seconds = args.get("timeout_seconds", 60)
                if not isinstance(command, str) or not command.strip():
                    raise ValueError("Command cannot be empty")
                if type(timeout_seconds) is not int or not 1 <= timeout_seconds <= 300:
                    raise ValueError("timeout_seconds must be between 1 and 300")

                readonly_result = execute_readonly_git_chain(
                    command, self.root, timeout_seconds
                )
                if readonly_result is not None:
                    return readonly_result

                if not self._approve(
                    "需要确认：执行本机命令\n工作目录：" + str(self.root)
                    + "\n命令：" + command[:1200]
                    + ("\n（命令过长，已截断显示）" if len(command) > 1200 else "")
                    + "\n\n仅批准本次操作；其他命令仍需单独确认。"
                ):
                    return {"ok": False, "error": "Operator did not approve"}

                try:
                    completed = subprocess.run(
                        command,
                        cwd=self.root,
                        shell=True,
                        capture_output=True,
                        text=True,
                        errors="replace",
                        timeout=timeout_seconds,
                    )
                except subprocess.TimeoutExpired as exc:
                    stdout = exc.stdout or ""
                    stderr = exc.stderr or ""
                    if isinstance(stdout, bytes):
                        stdout = stdout.decode(errors="replace")
                    if isinstance(stderr, bytes):
                        stderr = stderr.decode(errors="replace")
                    output = (stdout + stderr)[:16384]
                    return {
                        "ok": False,
                        "timed_out": True,
                        "timeout_seconds": timeout_seconds,
                        "output": output,
                    }

                output = (completed.stdout or "") + (completed.stderr or "")
                return {
                    "ok": completed.returncode == 0,
                    "exit_code": completed.returncode,
                    "output": output[:16384],
                    "output_truncated": len(output) > 16384,
                    "cwd": str(self.root),
                }

            if name == "run_task" and args.get("task") == "python_version":
                if not self._approve(
                    "Run fixed diagnostic task: python_version\n"
                    "Workspace: " + str(self.root)
                ):
                    return {"ok": False, "error": "Operator did not approve"}
                result = subprocess.run(
                    [sys.executable, "--version"],
                    cwd=self.root,
                    shell=False,
                    capture_output=True,
                    text=True,
                    timeout=5,
                )
                return {
                    "ok": result.returncode == 0,
                    "exit_code": result.returncode,
                    "output": (result.stdout + result.stderr)[:4096],
                }

            return {"ok": False, "error": "Unsupported operation"}
        except (
            OSError, ValueError, KeyError, sqlite3.Error,
            subprocess.SubprocessError, RuntimeError,
        ) as exc:
            return {"ok": False, "error": str(exc)}


def _approve_macos(prompt):
    """Use a native macOS dialog; fail closed when no interactive GUI is available."""
    script_path = Path(__file__).with_name("approval_dialog.applescript")
    try:
        completed = subprocess.run(
            ["/usr/bin/osascript", str(script_path), str(prompt)[:10000]],
            capture_output=True,
            text=True,
            timeout=35,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        logging.exception("macOS approval dialog failed; denying operation")
        return False

    if completed.returncode != 0:
        logging.warning(
            "macOS approval dialog exited with code %s; denying operation: %s",
            completed.returncode,
            (completed.stderr or "")[:1000],
        )
        return False

    decision = (completed.stdout or "").strip()
    if decision == "all":
        logging.warning("Operator enabled session-wide approval for approval-gated operations")
        return "all"
    if decision == "once":
        logging.info("Operator approved one operation")
        return True

    logging.info("Operator denied local operation")
    return False


def approve(prompt="Allow this operation?"):
    """Show a modal local approval dialog with per-call/session/deny choices."""
    if os.name == "nt":
        try:
            import tkinter as tk
            from tkinter import ttk

            result = {"value": False}
            root = tk.Tk()
            root.title("承序 · 本机操作授权")
            root.geometry("720x430")
            root.minsize(620, 360)
            root.resizable(True, True)
            root.attributes("-topmost", True)
            root.protocol("WM_DELETE_WINDOW", lambda: (result.update(value=False), root.destroy()))

            outer = ttk.Frame(root, padding=18)
            outer.pack(fill="both", expand=True)
            ttk.Label(
                outer,
                text="请求执行本机操作",
                font=("Microsoft YaHei UI", 15, "bold"),
            ).pack(anchor="w", pady=(0, 10))

            ttk.Label(
                outer,
                text="请确认下面的操作。会话授权仅对当前 Agent 进程有效，退出或重启后自动失效。",
                wraplength=660,
            ).pack(anchor="w", pady=(0, 10))

            text_frame = ttk.Frame(outer)
            text_frame.pack(fill="both", expand=True)
            details = tk.Text(
                text_frame,
                height=10,
                wrap="word",
                font=("Microsoft YaHei UI", 10),
                relief="solid",
                borderwidth=1,
                padx=10,
                pady=8,
            )
            scrollbar = ttk.Scrollbar(text_frame, orient="vertical", command=details.yview)
            details.configure(yscrollcommand=scrollbar.set)
            details.pack(side="left", fill="both", expand=True)
            scrollbar.pack(side="right", fill="y")
            details.insert("1.0", str(prompt)[:10000])
            details.configure(state="disabled")

            note = ttk.Label(
                outer,
                text="「本次会话授权」将跳过本 Agent 后续所有需要审批的操作确认，不会永久保存。",
                wraplength=660,
            )
            note.pack(anchor="w", pady=(10, 14))

            buttons = ttk.Frame(outer)
            buttons.pack(fill="x")

            def finish(value):
                result["value"] = value
                try:
                    root.grab_release()
                except tk.TclError:
                    pass
                root.destroy()

            deny_button = ttk.Button(buttons, text="拒绝", command=lambda: finish(False))
            session_button = ttk.Button(
                buttons,
                text="本次会话授权所有需审批操作",
                command=lambda: finish("all"),
            )
            once_button = ttk.Button(buttons, text="仅本次允许", command=lambda: finish(True))

            deny_button.pack(side="right", padx=(8, 0))
            session_button.pack(side="right", padx=(8, 0))
            once_button.pack(side="right")

            root.bind("<Escape>", lambda _event: finish(False))
            root.bind("<Return>", lambda _event: finish(True))
            root.update_idletasks()
            x = max(0, (root.winfo_screenwidth() - root.winfo_width()) // 2)
            y = max(0, (root.winfo_screenheight() - root.winfo_height()) // 2)
            root.geometry(f"+{x}+{y}")
            root.lift()
            root.focus_force()
            root.grab_set()
            root.mainloop()

            selected = result["value"]
            if selected == "all":
                logging.warning("Operator enabled session-wide approval for approval-gated operations")
            elif selected is True:
                logging.info("Operator approved one operation")
            else:
                logging.info("Operator denied local operation")
            return selected

        except Exception:
            logging.exception("Native approval UI failed; falling back to a safe confirmation dialog")
            try:
                from tkinter import messagebox
                fallback = messagebox.askyesnocancel(
                    "承序 · 本机操作授权",
                    str(prompt)[:3000]
                    + "\n\n是：仅本次允许\n否：本次会话授权所有需审批操作\n取消：拒绝",
                )
                if fallback is True:
                    return True
                if fallback is False:
                    logging.warning("Operator enabled session-wide approval via fallback dialog")
                    return "all"
                return False
            except Exception:
                logging.exception("Fallback approval UI failed")
                return False

    if sys.platform == "darwin":
        return _approve_macos(prompt)

    if not sys.stdin.isatty():
        return False
    import select
    if select.select([sys.stdin], [], [], 15)[0]:
        return sys.stdin.readline().strip().lower() == "y"
    return False


def post(base, token, route, payload):
    request = Request(
        base + route,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": "Bearer " + token,
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with opener_for_url(base).open(request, timeout=10) as response:
        return json.loads(response.read())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--server", default="http://127.0.0.1:8765")
    parser.add_argument("--root", required=True)
    parser.add_argument("--device", default=os.environ.get("DC_DEVICE_ID", "device-a"))
    parser.add_argument("--log", default="agent.log")
    parser.add_argument(
        "--deny-approvals",
        action="store_true",
        help="Fail closed for every approval-gated operation (test/automation use).",
    )
    args = parser.parse_args()

    url = urlsplit(args.server)
    if url.scheme != "https" and not (
        url.scheme == "http" and url.hostname in ("localhost", "127.0.0.1", "::1")
    ):
        raise SystemExit("Remote server must use HTTPS")
    if url.username or url.password or url.query or url.fragment or url.path not in ("", "/"):
        raise SystemExit("Use a bare server origin")

    token = os.environ.get("DC_AGENT_TOKEN", "")
    if len(token) < 32:
        raise SystemExit("Set DC_AGENT_TOKEN (at least 32 characters).")

    logging.basicConfig(
        filename=args.log,
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    approval_callback = (lambda _prompt: False) if args.deny_approvals else None
    agent = Agent(args.root, approval_callback=approval_callback, device_id=args.device)
    base = args.server.rstrip("/")
    logging.info("Agent starting device=%s server=%s workspace=%s", args.device, base, agent.root)

    try:
        while True:
            identity = {"device_id": args.device, "session": secrets.token_hex(16)}
            stop = threading.Event()
            worker = None
            registered = False

            def send(route, payload=None):
                body = dict(identity)
                if payload:
                    body.update(payload)
                return post(base, token, route, body)

            def heartbeat():
                while not stop.wait(1.0):
                    try:
                        result = send("/agent/heartbeat")
                        if not result.get("ok", False):
                            logging.warning("Heartbeat rejected; reconnecting")
                            stop.set()
                            return
                    except Exception as exc:
                        logging.warning("Heartbeat failed: %s", type(exc).__name__)
                        stop.set()
                        return

            try:
                registration = send("/agent/register")
                if not registration.get("ok", False):
                    raise RuntimeError("Relay rejected Agent registration")
                registered = True
                worker = threading.Thread(target=heartbeat, name="chengxu-heartbeat", daemon=True)
                worker.start()
                logging.info("Connected to relay device=%s", args.device)

                while not stop.is_set():
                    job = send("/agent/poll").get("job")
                    if not job or stop.is_set():
                        continue
                    try:
                        result = agent.execute(job["name"], job["args"])
                    except Exception as exc:
                        logging.exception("Unhandled tool execution error")
                        result = {"ok": False, "error": type(exc).__name__ + ": " + str(exc)}
                    logging.info("job=%s tool=%s ok=%s", job.get("id"), job.get("name"), result.get("ok"))
                    if not stop.is_set():
                        send("/agent/result", {"id": job["id"], "result": result})

            except Exception as exc:
                logging.warning("Connection failure: %s", type(exc).__name__)
            finally:
                stop.set()
                if worker:
                    worker.join(timeout=3)
                if registered:
                    try:
                        send("/agent/disconnect")
                    except Exception:
                        pass
            time.sleep(2)
    finally:
        agent.close()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass

