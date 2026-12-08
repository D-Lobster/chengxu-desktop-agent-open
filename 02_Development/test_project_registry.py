import hashlib
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from agent import Agent
from workstation_store import SCHEMA_VERSION, WorkstationStore


class ProjectRegistryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.workspace = self.base / "workspace"
        self.workspace.mkdir()
        self.state_dir = self.base / "state"
        self.project = self.workspace / "demo-project"
        self.project.mkdir()
        (self.project / "PROJECT_HANDOFF.md").write_text(
            "# Demo handoff\n", encoding="utf-8"
        )
        self.agent = Agent(
            self.workspace,
            approval_callback=lambda _prompt: True,
            state_dir=self.state_dir,
        )

    def tearDown(self):
        self.agent.close()
        self.temp.cleanup()

    def call(self, tool_name, **args):
        return self.agent.execute(tool_name, args)

    def register(self, **extra):
        args = {
            "path": "demo-project",
            "name": "Demo Project",
            "project_type": "embedded",
            "chip_family": "TS8XXX",
            "chip_model": "TS8001",
            "sdk_name": "TS800X SDK",
            "sdk_version": "1.6.4",
            "build_profile": "ts800x-keil",
            "handoff_relpath": "PROJECT_HANDOFF.md",
        }
        args.update(extra)
        return self.call("register_project", **args)

    def test_01_database_schema_is_versioned_and_local(self):
        store = WorkstationStore(self.state_dir)
        self.assertTrue(store.db_path.is_file())
        connection = sqlite3.connect(store.db_path)
        try:
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            self.assertEqual(version, SCHEMA_VERSION)
            tables = {
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            self.assertTrue({"projects", "tasks", "evidence", "schema_migrations"} <= tables)
        finally:
            connection.close()

    def test_02_register_list_get_and_idempotency(self):
        first = self.register()
        self.assertTrue(first["ok"], first)
        self.assertTrue(first["created"])
        project_id = first["project"]["id"]
        self.assertEqual(first["project"]["chip_model"], "TS8001")

        second = self.register()
        self.assertTrue(second["ok"], second)
        self.assertFalse(second["created"])
        self.assertEqual(second["project"]["id"], project_id)

        listed = self.call("list_projects")
        self.assertEqual(listed["count"], 1)
        self.assertEqual(listed["projects"][0]["id"], project_id)

        fetched = self.call("get_project", project_id=project_id)
        self.assertTrue(fetched["root_exists"])
        self.assertEqual(fetched["project"]["name"], "Demo Project")

    def test_03_update_and_soft_archive(self):
        registered = self.register()
        project_id = registered["project"]["id"]

        updated = self.call(
            "update_project",
            project_id=project_id,
            sdk_version="1.6.5",
            description="Updated metadata",
        )
        self.assertTrue(updated["ok"], updated)
        self.assertEqual(updated["project"]["sdk_version"], "1.6.5")
        self.assertEqual(updated["project"]["description"], "Updated metadata")

        archived = self.call("archive_project", project_id=project_id)
        self.assertEqual(archived["project"]["status"], "archived")
        self.assertEqual(self.call("list_projects")["count"], 0)
        all_projects = self.call("list_projects", include_archived=True)
        self.assertEqual(all_projects["count"], 1)
        self.assertTrue(self.project.is_dir())

    def test_04_workspace_and_project_reference_boundaries(self):
        escaped = self.call("register_project", path="../outside")
        self.assertFalse(escaped["ok"])

        escaped_reference = self.register(
            handoff_relpath="../outside.md"
        )
        self.assertFalse(escaped_reference["ok"])

        absolute_reference = self.register(
            handoff_relpath=str(self.base / "outside.md")
        )
        self.assertFalse(absolute_reference["ok"])

    def test_05_persistent_registry_survives_agent_restart(self):
        registered = self.register()
        project_id = registered["project"]["id"]
        self.agent.close()

        second_agent = Agent(
            self.workspace,
            approval_callback=lambda _prompt: True,
            state_dir=self.state_dir,
        )
        try:
            listed = second_agent.execute("list_projects", {})
            self.assertEqual(listed["count"], 1)
            self.assertEqual(listed["projects"][0]["id"], project_id)
        finally:
            second_agent.close()

    def test_06_inspect_project_reports_handoff_and_git_state(self):
        registered = self.register()
        project_id = registered["project"]["id"]

        inspected = self.call("inspect_project", project_id=project_id)
        self.assertTrue(inspected["ok"], inspected)
        self.assertTrue(inspected["root_exists"])
        self.assertTrue(inspected["handoff_exists"])
        self.assertFalse(inspected["git"]["available"])

        init = __import__("subprocess").run(
            ["git", "init", "-b", "main"],
            cwd=self.project,
            capture_output=True,
            text=True,
        )
        self.assertEqual(init.returncode, 0, init.stderr)
        for key, value in (
            ("user.name", "Chengxu Test"),
            ("user.email", "chengxu-test@example.invalid"),
        ):
            configured = __import__("subprocess").run(
                ["git", "config", key, value],
                cwd=self.project,
                capture_output=True,
                text=True,
            )
            self.assertEqual(configured.returncode, 0, configured.stderr)
        staged = __import__("subprocess").run(
            ["git", "add", "PROJECT_HANDOFF.md"],
            cwd=self.project,
            capture_output=True,
            text=True,
        )
        self.assertEqual(staged.returncode, 0, staged.stderr)
        committed = __import__("subprocess").run(
            ["git", "commit", "-m", "test baseline"],
            cwd=self.project,
            capture_output=True,
            text=True,
        )
        self.assertEqual(committed.returncode, 0, committed.stderr)

        clean = self.call("inspect_project", project_id=project_id)
        self.assertTrue(clean["git"]["available"])
        self.assertEqual(clean["git"]["branch"], "main")
        self.assertFalse(clean["git"]["dirty"])

        (self.project / "untracked.txt").write_text("change", encoding="utf-8")
        dirty = self.call("inspect_project", project_id=project_id)
        self.assertTrue(dirty["git"]["dirty"])

    def test_07_concurrent_project_registration(self):
        for index in range(8):
            (self.workspace / ("project-" + str(index))).mkdir()

        def register_one(index):
            return self.call(
                "register_project",
                path="project-" + str(index),
                name="Project " + str(index),
            )

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(register_one, range(8)))
        self.assertTrue(all(item["ok"] and item["created"] for item in results))
        self.assertEqual(self.call("list_projects")["count"], 8)

    def test_08_workspace_filter_hides_out_of_scope_database_rows(self):
        registered = self.register()
        project_id = registered["project"]["id"]
        outside = self.base / "outside-project"
        outside.mkdir()
        store = WorkstationStore(self.state_dir)
        store.register_project(str(outside), name="Outside")
        listed = self.call("list_projects")
        self.assertEqual(listed["count"], 1)
        self.assertEqual(listed["projects"][0]["id"], project_id)


    def test_09_background_task_history_and_logs_survive_agent_restart(self):
        registered = self.register()
        project_id = registered["project"]["id"]
        script = self.project / "persistent_task.py"
        script.write_text(
            "import sys\n"
            "print('PERSISTENT_TASK_STDOUT', flush=True)\n"
            "print('PERSISTENT_TASK_STDERR', file=sys.stderr, flush=True)\n",
            encoding="utf-8",
        )
        command = subprocess.list2cmdline([sys.executable, "-u", str(script)])
        started = self.call(
            "start_background_task",
            command=command,
            cwd="demo-project",
        )
        self.assertTrue(started["ok"], started)
        task_id = started["task_id"]

        deadline = time.monotonic() + 10
        status = self.call("get_task_status", task_id=task_id)
        while status["status"] not in ("completed", "failed", "stopped") and time.monotonic() < deadline:
            time.sleep(0.05)
            status = self.call("get_task_status", task_id=task_id)
        self.assertEqual(status["status"], "completed", status)
        self.assertEqual(status["exit_code"], 0)

        # A graceful Agent shutdown must not remove task logs or history.
        self.agent.close()
        restarted = Agent(
            self.workspace,
            approval_callback=lambda _prompt: True,
            state_dir=self.state_dir,
        )
        try:
            history = restarted.execute("list_tasks", {})
            persisted = [item for item in history["tasks"] if item["task_id"] == task_id]
            self.assertEqual(len(persisted), 1)
            self.assertEqual(persisted[0]["status"], "completed")
            self.assertEqual(persisted[0]["project_id"], project_id)
            self.assertTrue(persisted[0]["persistent"])

            restored_status = restarted.execute("get_task_status", {"task_id": task_id})
            self.assertEqual(restored_status["status"], "completed")
            restored_logs = restarted.execute(
                "read_task_logs",
                {"task_id": task_id, "stream": "both", "tail": True, "max_bytes": 4096},
            )
            self.assertIn("PERSISTENT_TASK_STDOUT", restored_logs["streams"]["stdout"]["text"])
            self.assertIn("PERSISTENT_TASK_STDERR", restored_logs["streams"]["stderr"]["text"])

            evidence = restarted.execute("list_evidence", {"project_id": project_id})
            kinds = {item["kind"] for item in evidence["evidence"]}
            self.assertTrue(
                {"task_result", "task_stdout_log", "task_stderr_log"} <= kinds,
                evidence,
            )
            stdout_evidence = next(
                item for item in evidence["evidence"]
                if item["kind"] == "task_stdout_log" and item["task_id"] == task_id
            )
            self.assertEqual(len(stdout_evidence["sha256"]), 64)
            self.assertGreater(stdout_evidence["size_bytes"], 0)
            self.assertTrue(
                (self.state_dir / stdout_evidence["artifact_path"]).is_file()
            )
        finally:
            restarted.close()

    def test_10_record_and_list_hashed_project_evidence(self):
        registered = self.register()
        project_id = registered["project"]["id"]
        artifact = self.project / "build-output.hex"
        payload = b":020000040000FA\n:00000001FF\n"
        artifact.write_bytes(payload)

        recorded = self.call(
            "record_evidence",
            project_id=project_id,
            kind="build",
            result="success",
            summary="Build completed with zero errors and zero warnings.",
            artifact_path="build-output.hex",
            source_tool="keil_build",
        )
        self.assertTrue(recorded["ok"], recorded)
        evidence = recorded["evidence"]
        self.assertEqual(evidence["sha256"], hashlib.sha256(payload).hexdigest())
        self.assertEqual(evidence["size_bytes"], len(payload))
        self.assertEqual(evidence["artifact_path"], "build-output.hex")

        listed = self.call("list_evidence", project_id=project_id)
        self.assertEqual(listed["count"], 1)
        self.assertEqual(listed["evidence"][0]["id"], evidence["id"])

        escaped = self.call(
            "record_evidence",
            project_id=project_id,
            kind="build",
            result="success",
            summary="Must reject traversal",
            artifact_path="../outside.hex",
        )
        self.assertFalse(escaped["ok"])

    def test_11_orphaned_running_task_is_recovered_as_interrupted(self):
        registered = self.register()
        project_id = registered["project"]["id"]
        store = self.agent._store()
        task_id = uuid.uuid4().hex
        session_id = uuid.uuid4().hex
        log_dir = self.state_dir / "task-logs" / task_id
        log_dir.mkdir(parents=True)
        stdout_path = log_dir / "stdout.log"
        stderr_path = log_dir / "stderr.log"
        stdout_path.write_text("before restart\n", encoding="utf-8")
        stderr_path.write_text("", encoding="utf-8")

        store.create_task(
            task_id=task_id,
            command="py -3 build.py --token DO_NOT_PERSIST",
            cwd=self.project,
            workspace_root=self.workspace,
            stdout_path=stdout_path,
            stderr_path=stderr_path,
            agent_session_id=session_id,
            owner_pid=2147483647,
            project_id=project_id,
            device_id="test-device",
        )
        store.update_task(task_id, status="running", pid=2147483646)
        recovered = store.recover_orphaned_tasks(workspace_root=self.workspace)
        self.assertEqual(recovered, 1)
        row = store.get_task(task_id, workspace_root=self.workspace)
        self.assertEqual(row["status"], "interrupted")
        self.assertIn("[REDACTED]", row["command_redacted"])
        self.assertNotIn("DO_NOT_PERSIST", row["command_redacted"])



    def test_12_schema_v1_migrates_to_v2_owner_pid(self):
        legacy_state = self.base / "legacy-state"
        legacy_state.mkdir()
        database = legacy_state / "workstation.db"
        connection = sqlite3.connect(database)
        try:
            connection.execute(
                "CREATE TABLE tasks (id TEXT PRIMARY KEY, status TEXT NOT NULL, "
                "metadata_json TEXT NOT NULL DEFAULT '{}')"
            )
            connection.execute(
                "CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
            )
            connection.execute(
                "INSERT INTO schema_migrations(version, applied_at) VALUES (1, '2026-12-07T00:00:00+00:00')"
            )
            connection.execute("PRAGMA user_version=1")
            connection.commit()
        finally:
            connection.close()

        migrated = WorkstationStore(legacy_state)
        connection = sqlite3.connect(database)
        try:
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            columns = {
                row[1] for row in connection.execute("PRAGMA table_info(tasks)")
            }
            migration_versions = {
                row[0] for row in connection.execute(
                    "SELECT version FROM schema_migrations"
                )
            }
        finally:
            connection.close()
        self.assertEqual(version, 2)
        self.assertIn("owner_pid", columns)
        self.assertEqual(migration_versions, {1, 2})
        migrated.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
