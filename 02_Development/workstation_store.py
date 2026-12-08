"""Persistent local project/task/evidence metadata for Chengxu."""

import hashlib
import json
import os
import re
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path


SCHEMA_VERSION = 2
PROJECT_TYPES = {"embedded", "mobile", "web", "desktop", "other"}
BUILD_PROFILES = {"ts800x-keil", "cmake", "make", "python", "custom"}

PROJECT_COLUMNS = (
    "id", "name", "root_path", "status", "project_type", "description",
    "chip_family", "chip_model", "board", "sdk_name", "sdk_version",
    "build_profile", "build_config_relpath", "handoff_relpath",
    "progress_relpath", "created_at", "updated_at", "last_opened_at",
)


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def default_state_dir():
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA")
        if base:
            return Path(base) / "Chengxu" / "state"
        return Path.home() / "AppData" / "Local" / "Chengxu" / "state"
    if __import__("sys").platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Chengxu" / "state"
    base = os.environ.get("XDG_STATE_HOME")
    return (Path(base) if base else Path.home() / ".local" / "state") / "chengxu"


def _clean_optional(value, field, max_length):
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(field + " must be text")
    value = value.strip()
    if len(value) > max_length:
        raise ValueError(field + " exceeds " + str(max_length) + " characters")
    return value or None


def _canonical_root(root_path):
    try:
        root = Path(root_path).expanduser().resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise ValueError("Project root does not exist: " + str(exc)) from exc
    if not root.is_dir():
        raise ValueError("Project root must be a directory")
    return str(root), os.path.normcase(str(root))


class WorkstationStore:
    """SQLite-backed local metadata store. Project source files are never copied."""

    def __init__(self, state_dir=None):
        self.state_dir = Path(state_dir).expanduser() if state_dir else default_state_dir()
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.state_dir / "workstation.db"
        self._initialize()

    def _connect(self):
        connection = sqlite3.connect(
            str(self.db_path),
            timeout=5.0,
            isolation_level=None,
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=5000")
        return connection

    def _initialize(self):
        connection = self._connect()
        try:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("BEGIN IMMEDIATE")
            version = int(connection.execute("PRAGMA user_version").fetchone()[0])
            if version > SCHEMA_VERSION:
                raise RuntimeError(
                    "Workstation database schema is newer than this Agent"
                )
            if version == 0:
                connection.execute("""
                    CREATE TABLE projects (
                        id TEXT PRIMARY KEY,
                        name TEXT NOT NULL,
                        root_path TEXT NOT NULL,
                        root_path_key TEXT NOT NULL UNIQUE,
                        status TEXT NOT NULL DEFAULT 'active'
                            CHECK(status IN ('active', 'archived')),
                        project_type TEXT NOT NULL DEFAULT 'other',
                        description TEXT,
                        chip_family TEXT,
                        chip_model TEXT,
                        board TEXT,
                        sdk_name TEXT,
                        sdk_version TEXT,
                        build_profile TEXT,
                        build_config_relpath TEXT,
                        handoff_relpath TEXT,
                        progress_relpath TEXT,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL,
                        last_opened_at TEXT
                    )
                """)
                connection.execute("""
                    CREATE INDEX idx_projects_status_updated
                    ON projects(status, updated_at DESC)
                """)
                connection.execute("""
                    CREATE TABLE tasks (
                        id TEXT PRIMARY KEY,
                        project_id TEXT,
                        agent_session_id TEXT,
                        device_id TEXT,
                        command_redacted TEXT,
                        cwd_relpath TEXT,
                        status TEXT NOT NULL,
                        pid INTEGER,
                        exit_code INTEGER,
                        started_at TEXT,
                        finished_at TEXT,
                        duration_ms INTEGER,
                        stdout_path TEXT,
                        stderr_path TEXT,
                        stdout_bytes INTEGER NOT NULL DEFAULT 0,
                        stderr_bytes INTEGER NOT NULL DEFAULT 0,
                        stdout_truncated INTEGER NOT NULL DEFAULT 0,
                        stderr_truncated INTEGER NOT NULL DEFAULT 0,
                        failure_reason TEXT,
                        metadata_json TEXT NOT NULL DEFAULT '{}',
                        FOREIGN KEY(project_id) REFERENCES projects(id)
                            ON DELETE SET NULL
                    )
                """)
                connection.execute("""
                    CREATE INDEX idx_tasks_project_started
                    ON tasks(project_id, started_at DESC)
                """)
                connection.execute("""
                    CREATE TABLE evidence (
                        id TEXT PRIMARY KEY,
                        project_id TEXT NOT NULL,
                        task_id TEXT,
                        kind TEXT NOT NULL,
                        artifact_path TEXT,
                        sha256 TEXT,
                        size_bytes INTEGER,
                        result TEXT,
                        summary_json TEXT NOT NULL DEFAULT '{}',
                        source_tool TEXT,
                        created_at TEXT NOT NULL,
                        FOREIGN KEY(project_id) REFERENCES projects(id)
                            ON DELETE CASCADE,
                        FOREIGN KEY(task_id) REFERENCES tasks(id)
                            ON DELETE SET NULL
                    )
                """)
                connection.execute("""
                    CREATE INDEX idx_evidence_project_created
                    ON evidence(project_id, created_at DESC)
                """)
                connection.execute("""
                    CREATE TABLE schema_migrations (
                        version INTEGER PRIMARY KEY,
                        applied_at TEXT NOT NULL
                    )
                """)
                connection.execute(
                    "INSERT INTO schema_migrations(version, applied_at) VALUES (?, ?)",
                    (1, utc_now()),
                )
                connection.execute("PRAGMA user_version=1")
                version = 1

            if version < 2:
                task_columns = {
                    row["name"]
                    for row in connection.execute("PRAGMA table_info(tasks)")
                }
                if "owner_pid" not in task_columns:
                    connection.execute("ALTER TABLE tasks ADD COLUMN owner_pid INTEGER")
                connection.execute(
                    "CREATE INDEX IF NOT EXISTS idx_tasks_owner_status "
                    "ON tasks(owner_pid, status)"
                )
                connection.execute(
                    "INSERT OR IGNORE INTO schema_migrations(version, applied_at) VALUES (?, ?)",
                    (2, utc_now()),
                )
                connection.execute("PRAGMA user_version=2")
            connection.commit()
        except Exception:
            if connection.in_transaction:
                connection.rollback()
            raise
        finally:
            connection.close()

    @staticmethod
    def _row_to_project(row):
        return {column: row[column] for column in PROJECT_COLUMNS}

    @staticmethod
    def _validate_project_fields(fields):
        clean = {}
        limits = {
            "name": 128,
            "description": 2000,
            "chip_family": 80,
            "chip_model": 80,
            "board": 128,
            "sdk_name": 128,
            "sdk_version": 80,
            "build_config_relpath": 4096,
            "handoff_relpath": 4096,
            "progress_relpath": 4096,
        }
        for field, limit in limits.items():
            if field in fields:
                value = fields[field]
                if field == "name":
                    if not isinstance(value, str) or not value.strip():
                        raise ValueError("name must be non-empty text")
                    value = value.strip()
                    if len(value) > limit:
                        raise ValueError("name exceeds 128 characters")
                else:
                    value = _clean_optional(value, field, limit)
                clean[field] = value

        if "project_type" in fields:
            value = fields["project_type"]
            if value not in PROJECT_TYPES:
                raise ValueError("Unsupported project_type")
            clean["project_type"] = value

        if "build_profile" in fields:
            value = fields["build_profile"]
            if value is not None and value not in BUILD_PROFILES:
                raise ValueError("Unsupported build_profile")
            clean["build_profile"] = value

        return clean

    def register_project(self, root_path, **fields):
        canonical, root_key = _canonical_root(root_path)
        clean = self._validate_project_fields(fields)
        name = clean.get("name") or Path(canonical).name or canonical
        now = utc_now()
        project_id = uuid.uuid4().hex

        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT * FROM projects WHERE root_path_key=?",
                (root_key,),
            ).fetchone()
            if existing:
                connection.commit()
                return {
                    "ok": True,
                    "created": False,
                    "project": self._row_to_project(existing),
                }

            connection.execute("""
                INSERT INTO projects (
                    id, name, root_path, root_path_key, status, project_type,
                    description, chip_family, chip_model, board, sdk_name,
                    sdk_version, build_profile, build_config_relpath,
                    handoff_relpath, progress_relpath, created_at, updated_at
                ) VALUES (?, ?, ?, ?, 'active', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                project_id, name, canonical, root_key,
                clean.get("project_type", "other"),
                clean.get("description"),
                clean.get("chip_family"),
                clean.get("chip_model"),
                clean.get("board"),
                clean.get("sdk_name"),
                clean.get("sdk_version"),
                clean.get("build_profile"),
                clean.get("build_config_relpath"),
                clean.get("handoff_relpath"),
                clean.get("progress_relpath"),
                now, now,
            ))
            row = connection.execute(
                "SELECT * FROM projects WHERE id=?",
                (project_id,),
            ).fetchone()
            connection.commit()
            return {
                "ok": True,
                "created": True,
                "project": self._row_to_project(row),
            }
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def list_projects(self, include_archived=False, max_results=100):
        if type(include_archived) is not bool:
            raise ValueError("include_archived must be a boolean")
        if type(max_results) is not int or not 1 <= max_results <= 200:
            raise ValueError("max_results must be between 1 and 200")
        connection = self._connect()
        try:
            if include_archived:
                rows = connection.execute(
                    "SELECT * FROM projects ORDER BY updated_at DESC LIMIT ?",
                    (max_results,),
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT * FROM projects WHERE status='active' "
                    "ORDER BY updated_at DESC LIMIT ?",
                    (max_results,),
                ).fetchall()
            return [self._row_to_project(row) for row in rows]
        finally:
            connection.close()

    def get_project(self, project_id):
        if not isinstance(project_id, str) or len(project_id) != 32:
            raise ValueError("Invalid project_id")
        if any(char not in "0123456789abcdef" for char in project_id):
            raise ValueError("Invalid project_id")
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT * FROM projects WHERE id=?",
                (project_id,),
            ).fetchone()
            return self._row_to_project(row) if row else None
        finally:
            connection.close()

    def update_project(self, project_id, **fields):
        if not fields:
            raise ValueError("At least one project field is required")
        clean = self._validate_project_fields(fields)
        if not clean:
            raise ValueError("No supported project fields were supplied")
        clean["updated_at"] = utc_now()
        assignments = ", ".join(field + "=?" for field in clean)
        values = list(clean.values()) + [project_id]

        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            cursor = connection.execute(
                "UPDATE projects SET " + assignments + " WHERE id=?",
                values,
            )
            if cursor.rowcount == 0:
                connection.rollback()
                return None
            row = connection.execute(
                "SELECT * FROM projects WHERE id=?",
                (project_id,),
            ).fetchone()
            connection.commit()
            return self._row_to_project(row)
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def archive_project(self, project_id):
        now = utc_now()
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            cursor = connection.execute(
                "UPDATE projects SET status='archived', updated_at=? WHERE id=?",
                (now, project_id),
            )
            if cursor.rowcount == 0:
                connection.rollback()
                return None
            row = connection.execute(
                "SELECT * FROM projects WHERE id=?",
                (project_id,),
            ).fetchone()
            connection.commit()
            return self._row_to_project(row)
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def touch_project(self, project_id):
        now = utc_now()
        connection = self._connect()
        try:
            connection.execute(
                "UPDATE projects SET last_opened_at=?, updated_at=? WHERE id=?",
                (now, now, project_id),
            )
        finally:
            connection.close()

    @property
    def task_logs_dir(self):
        return self.state_dir / "task-logs"

    @staticmethod
    def _valid_id(value, field):
        if (
            not isinstance(value, str)
            or len(value) != 32
            or any(char not in "0123456789abcdef" for char in value)
        ):
            raise ValueError("Invalid " + field)
        return value

    @staticmethod
    def redact_command(command):
        if not isinstance(command, str):
            return "[command omitted]"
        value = command[:4096]
        patterns = (
            r"(?i)(--?(?:token|password|passwd|secret|api[-_]?key|access[-_]?key)\s+)(?:'[^']*'|\"[^\"]*\"|\S+)",
            r"(?i)(--?(?:token|password|passwd|secret|api[-_]?key|access[-_]?key)\s*=\s*)(?:'[^']*'|\"[^\"]*\"|[^\s;&]+)",
            r"(?i)(\b(?:api[_-]?key|access[_-]?key|client[_-]?secret|password|passwd|secret|token)\s*=\s*)(?:'[^']*'|\"[^\"]*\"|[^\s;&]+)",
            r"(?i)(authorization\s*[:=]\s*)(?:bearer\s+)?[A-Za-z0-9._~+/=-]+",
            r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]+",
        )
        for pattern in patterns:
            value = re.sub(pattern, lambda match: match.group(1) + "[REDACTED]", value)
        return value

    @staticmethod
    def _pid_is_alive(pid):
        if type(pid) is not int or pid <= 0:
            return False
        try:
            os.kill(pid, 0)
            return True
        except PermissionError:
            return True
        except ProcessLookupError:
            return False
        except OSError as exc:
            if getattr(exc, "winerror", None) in (87, 1168):
                return False
            if getattr(exc, "errno", None) in (3,):
                return False
            return True

    def find_project_for_path(self, path, workspace_root=None):
        try:
            target = Path(path).resolve(strict=True)
        except (OSError, RuntimeError) as exc:
            raise ValueError("Task working directory does not exist") from exc
        connection = self._connect()
        try:
            rows = connection.execute(
                "SELECT * FROM projects WHERE status='active'"
            ).fetchall()
            matches = []
            for row in rows:
                try:
                    root = Path(row["root_path"]).resolve(strict=True)
                    if workspace_root is not None:
                        authorized = Path(workspace_root).resolve(strict=True)
                        if not root.is_relative_to(authorized):
                            continue
                    if target.is_relative_to(root):
                        matches.append((len(str(root)), self._row_to_project(row)))
                except (OSError, RuntimeError, ValueError):
                    continue
            if not matches:
                return None
            matches.sort(key=lambda item: item[0], reverse=True)
            return matches[0][1]
        finally:
            connection.close()

    def create_task(
        self,
        task_id,
        command,
        cwd,
        workspace_root,
        stdout_path,
        stderr_path,
        agent_session_id,
        owner_pid,
        project_id=None,
        device_id=None,
        started_at=None,
    ):
        self._valid_id(task_id, "task_id")
        self._valid_id(agent_session_id, "agent_session_id")
        try:
            root = Path(workspace_root).resolve(strict=True)
            working = Path(cwd).resolve(strict=True)
            cwd_relpath = working.relative_to(root).as_posix() or "."
        except (OSError, RuntimeError, ValueError) as exc:
            raise ValueError("Task working directory must be inside the authorized Workspace") from exc
        if project_id is not None:
            self._valid_id(project_id, "project_id")
            project = self.get_project(project_id)
            if project is None or project["status"] != "active":
                raise ValueError("Unknown or archived project_id")
            project_root = Path(project["root_path"]).resolve(strict=True)
            if not working.is_relative_to(project_root):
                raise ValueError("Task working directory is outside the selected project")
        else:
            project = self.find_project_for_path(working, workspace_root=root)
            project_id = project["id"] if project else None

        now = started_at or utc_now()
        metadata = {
            "workspace_root": str(root),
            "command_redaction_version": 1,
        }
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """
                INSERT INTO tasks (
                    id, project_id, agent_session_id, device_id,
                    command_redacted, cwd_relpath, status, pid, started_at,
                    stdout_path, stderr_path, owner_pid, metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?, 'starting', NULL, ?, ?, ?, ?, ?)
                """,
                (
                    task_id,
                    project_id,
                    agent_session_id,
                    device_id,
                    self.redact_command(command),
                    cwd_relpath,
                    now,
                    str(stdout_path),
                    str(stderr_path),
                    owner_pid,
                    json.dumps(metadata, ensure_ascii=False),
                ),
            )
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()
        return self.get_task(task_id)

    def update_task(self, task_id, **fields):
        self._valid_id(task_id, "task_id")
        allowed = {
            "project_id", "agent_session_id", "device_id", "command_redacted",
            "cwd_relpath", "status", "pid", "exit_code", "started_at",
            "finished_at", "duration_ms", "stdout_path", "stderr_path",
            "stdout_bytes", "stderr_bytes", "stdout_truncated",
            "stderr_truncated", "failure_reason", "metadata_json", "owner_pid",
        }
        clean = {}
        for key, value in fields.items():
            if key not in allowed:
                raise ValueError("Unsupported task field: " + key)
            if key in ("stdout_truncated", "stderr_truncated"):
                value = 1 if value else 0
            if key == "metadata_json" and isinstance(value, dict):
                value = json.dumps(value, ensure_ascii=False)
            clean[key] = value
        if not clean:
            raise ValueError("At least one task field is required")
        assignments = ", ".join(key + "=?" for key in clean)
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            cursor = connection.execute(
                "UPDATE tasks SET " + assignments + " WHERE id=?",
                list(clean.values()) + [task_id],
            )
            if cursor.rowcount == 0:
                connection.rollback()
                return None
            row = connection.execute(
                "SELECT * FROM tasks WHERE id=?", (task_id,)
            ).fetchone()
            connection.commit()
            return self._row_to_task(row)
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    @staticmethod
    def _row_to_task(row):
        result = dict(row)
        try:
            result["metadata"] = json.loads(result.pop("metadata_json") or "{}")
        except (TypeError, ValueError):
            result["metadata"] = {}
        result["stdout_truncated"] = bool(result.get("stdout_truncated"))
        result["stderr_truncated"] = bool(result.get("stderr_truncated"))
        return result

    def get_task(self, task_id, workspace_root=None):
        self._valid_id(task_id, "task_id")
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT * FROM tasks WHERE id=?", (task_id,)
            ).fetchone()
            if row is None:
                return None
            result = self._row_to_task(row)
        finally:
            connection.close()
        if workspace_root is not None:
            expected = os.path.normcase(str(Path(workspace_root).resolve(strict=False)))
            actual = os.path.normcase(str(result["metadata"].get("workspace_root", "")))
            if not actual or actual != expected:
                return None
        return result

    def list_tasks(self, workspace_root=None, project_id=None, max_results=100):
        if type(max_results) is not int or not 1 <= max_results <= 200:
            raise ValueError("max_results must be between 1 and 200")
        if project_id is not None:
            self._valid_id(project_id, "project_id")
        connection = self._connect()
        try:
            if project_id:
                rows = connection.execute(
                    "SELECT * FROM tasks WHERE project_id=? ORDER BY started_at DESC LIMIT ?",
                    (project_id, max_results * 20),
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT * FROM tasks ORDER BY started_at DESC LIMIT ?",
                    (max_results * 20,),
                ).fetchall()
            results = [self._row_to_task(row) for row in rows]
        finally:
            connection.close()
        if workspace_root is not None:
            expected = os.path.normcase(str(Path(workspace_root).resolve(strict=False)))
            results = [
                item for item in results
                if os.path.normcase(str(item["metadata"].get("workspace_root", ""))) == expected
            ]
        return results[:max_results]

    def recover_orphaned_tasks(self, workspace_root=None):
        active = self.list_tasks(workspace_root=workspace_root, max_results=200)
        recovered = 0
        for task in active:
            if task["status"] not in ("starting", "running", "stopping"):
                continue
            if self._pid_is_alive(task.get("owner_pid")):
                continue
            self.update_task(
                task["id"],
                status="interrupted",
                finished_at=utc_now(),
                failure_reason="Owning Agent process ended before task completion",
            )
            self.record_task_evidence(task["id"])
            recovered += 1
        return recovered

    @staticmethod
    def _sha256(path):
        digest = hashlib.sha256()
        size = 0
        with Path(path).open("rb") as stream:
            while True:
                chunk = stream.read(1024 * 1024)
                if not chunk:
                    break
                digest.update(chunk)
                size += len(chunk)
        return digest.hexdigest(), size

    def record_evidence(
        self,
        project_id,
        kind,
        result,
        summary,
        artifact_path=None,
        sha256=None,
        size_bytes=None,
        task_id=None,
        source_tool=None,
    ):
        self._valid_id(project_id, "project_id")
        if task_id is not None:
            self._valid_id(task_id, "task_id")
        if not isinstance(kind, str) or not kind or len(kind) > 64:
            raise ValueError("Invalid evidence kind")
        if result not in ("success", "failure", "warning", "info", "interrupted"):
            raise ValueError("Invalid evidence result")
        if not isinstance(summary, dict):
            summary = {"summary": str(summary)[:4000]}
        if source_tool is not None and (
            not isinstance(source_tool, str) or len(source_tool) > 128
        ):
            raise ValueError("Invalid source_tool")
        evidence_id = uuid.uuid4().hex
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            project = connection.execute(
                "SELECT id FROM projects WHERE id=?", (project_id,)
            ).fetchone()
            if project is None:
                raise ValueError("Unknown project_id")
            if task_id is not None:
                task = connection.execute(
                    "SELECT project_id FROM tasks WHERE id=?", (task_id,)
                ).fetchone()
                if task is None or task["project_id"] != project_id:
                    raise ValueError("Task does not belong to the selected project")
            connection.execute(
                """
                INSERT INTO evidence (
                    id, project_id, task_id, kind, artifact_path, sha256,
                    size_bytes, result, summary_json, source_tool, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    evidence_id, project_id, task_id, kind, artifact_path,
                    sha256, size_bytes, result,
                    json.dumps(summary, ensure_ascii=False),
                    source_tool, utc_now(),
                ),
            )
            row = connection.execute(
                "SELECT * FROM evidence WHERE id=?", (evidence_id,)
            ).fetchone()
            connection.commit()
            return self._row_to_evidence(row)
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    @staticmethod
    def _row_to_evidence(row):
        result = dict(row)
        try:
            result["summary"] = json.loads(result.pop("summary_json") or "{}")
        except (TypeError, ValueError):
            result["summary"] = {}
        return result

    def list_evidence(self, project_id, task_id=None, max_results=100):
        self._valid_id(project_id, "project_id")
        if task_id is not None:
            self._valid_id(task_id, "task_id")
        if type(max_results) is not int or not 1 <= max_results <= 200:
            raise ValueError("max_results must be between 1 and 200")
        connection = self._connect()
        try:
            if task_id:
                rows = connection.execute(
                    """
                    SELECT * FROM evidence
                    WHERE project_id=? AND task_id=?
                    ORDER BY created_at DESC LIMIT ?
                    """,
                    (project_id, task_id, max_results),
                ).fetchall()
            else:
                rows = connection.execute(
                    """
                    SELECT * FROM evidence
                    WHERE project_id=?
                    ORDER BY created_at DESC LIMIT ?
                    """,
                    (project_id, max_results),
                ).fetchall()
            return [self._row_to_evidence(row) for row in rows]
        finally:
            connection.close()

    def record_task_evidence(self, task_id):
        task = self.get_task(task_id)
        if not task or not task.get("project_id"):
            return []
        status = task["status"]
        result = (
            "success" if status == "completed"
            else "interrupted" if status == "interrupted"
            else "failure" if status == "failed"
            else "warning"
        )
        summary = {
            "task_id": task_id,
            "status": status,
            "exit_code": task.get("exit_code"),
            "duration_ms": task.get("duration_ms"),
            "command_redacted": task.get("command_redacted"),
            "cwd_relpath": task.get("cwd_relpath"),
            "failure_reason": task.get("failure_reason"),
        }
        created = [
            self.record_evidence(
                task["project_id"],
                "task_result",
                result,
                summary,
                task_id=task_id,
                source_tool="task_manager",
            )
        ]
        for stream_name in ("stdout", "stderr"):
            raw_path = task.get(stream_name + "_path")
            if not raw_path:
                continue
            path = Path(raw_path)
            if not path.is_file():
                continue
            try:
                relative = path.resolve(strict=True).relative_to(
                    self.state_dir.resolve(strict=True)
                ).as_posix()
                digest, size = self._sha256(path)
            except (OSError, RuntimeError, ValueError):
                continue
            created.append(
                self.record_evidence(
                    task["project_id"],
                    "task_" + stream_name + "_log",
                    result,
                    {
                        "task_id": task_id,
                        "stream": stream_name,
                        "artifact_base": "state",
                        "truncated": bool(task.get(stream_name + "_truncated")),
                    },
                    artifact_path=relative,
                    sha256=digest,
                    size_bytes=size,
                    task_id=task_id,
                    source_tool="task_manager",
                )
            )
        return created

    def close(self):
        """Connections are short-lived per operation; nothing remains open."""
        return None
