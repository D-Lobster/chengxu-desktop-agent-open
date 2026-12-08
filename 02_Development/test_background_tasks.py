import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from agent import Agent
from task_manager import BackgroundTaskManager, TERMINAL_STATES


class BackgroundTaskTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="chengxu-task-tests-")
        self.root = Path(self.temp.name)
        self.manager = BackgroundTaskManager()

    def tearDown(self):
        self.manager.close()
        self.temp.cleanup()

    def make_script(self, name, source):
        path = self.root / name
        path.write_text(source, encoding="utf-8")
        return path

    def command_for(self, script):
        return subprocess.list2cmdline(
            [sys.executable, "-X", "utf8", "-u", str(script)]
        )

    def wait_for_status(self, task_id, timeout=15):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            status = self.manager.get_status(task_id)
            if status["status"] in TERMINAL_STATES:
                return status
            time.sleep(0.05)
        self.fail("Task did not finish before timeout: " + task_id)

    def wait_for_log(self, task_id, marker, timeout=5):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            logs = self.manager.read_logs(
                task_id, stream="stdout", tail=True, max_bytes=4096
            )
            if marker in logs["streams"]["stdout"]["text"]:
                return
            time.sleep(0.05)
        self.fail("Log marker not observed: " + marker)

    def test_long_running_task_returns_immediately_and_captures_both_streams(self):
        script = self.make_script(
            "long_task.py",
            "import sys, time\n"
            "print('TASK_BEGIN', flush=True)\n"
            "print('TASK_STDERR', file=sys.stderr, flush=True)\n"
            "time.sleep(1.0)\n"
            "print('TASK_END', flush=True)\n",
        )
        started = time.monotonic()
        result = self.manager.start(self.command_for(script), self.root)
        self.assertTrue(result["ok"], result)
        self.assertLess(time.monotonic() - started, 0.8)
        self.assertEqual(result["status"], "running")
        self.wait_for_log(result["task_id"], "TASK_BEGIN")

        running = self.manager.get_status(result["task_id"])
        self.assertEqual(running["status"], "running")
        self.assertIsNone(running["exit_code"])
        self.assertGreater(running["pid"], 0)
        self.assertEqual(Path(running["cwd"]).resolve(), self.root.resolve())
        if sys.platform == "win32":
            self.assertTrue(running["job_managed"])

        finished = self.wait_for_status(result["task_id"])
        self.assertEqual(finished["status"], "completed")
        self.assertEqual(finished["exit_code"], 0)
        if sys.platform == "win32":
            self.assertTrue(finished["job_managed"])
        self.assertGreaterEqual(finished["duration_seconds"], 1.0)
        self.assertIn("TASK_END", finished["final_output"]["stdout"])
        self.assertIn("TASK_STDERR", finished["final_output"]["stderr"])

        logs = self.manager.read_logs(
            result["task_id"], stream="both", offset=0, max_bytes=4096
        )
        self.assertIn("TASK_BEGIN", logs["streams"]["stdout"]["text"])
        self.assertIn("TASK_STDERR", logs["streams"]["stderr"]["text"])

    def test_large_logs_are_drained_and_offsets_can_continue(self):
        script = self.make_script(
            "large_output.py",
            "import sys\n"
            "for index in range(3000):\n"
            "    print('OUT-%04d-' % index + 'x' * 48)\n"
            "    print('ERR-%04d-' % index + 'y' * 48, file=sys.stderr)\n",
        )
        result = self.manager.start(self.command_for(script), self.root)
        finished = self.wait_for_status(result["task_id"], timeout=20)
        self.assertEqual(finished["status"], "completed")
        self.assertEqual(finished["exit_code"], 0)
        self.assertGreater(finished["stdout_bytes"], 100000)
        self.assertGreater(finished["stderr_bytes"], 100000)

        first = self.manager.read_logs(
            result["task_id"], stream="stdout", offset=0, max_bytes=1024
        )["streams"]["stdout"]
        self.assertEqual(first["offset"], 0)
        self.assertEqual(first["next_offset"], 1024)

        second = self.manager.read_logs(
            result["task_id"],
            stream="stdout",
            offset=first["next_offset"],
            max_bytes=1024,
        )["streams"]["stdout"]
        self.assertEqual(second["offset"], 1024)
        self.assertEqual(second["next_offset"], 2048)

        latest = self.manager.read_logs(
            result["task_id"], stream="stdout", tail=True, max_bytes=1024
        )["streams"]["stdout"]
        self.assertIn("OUT-2999-", latest["text"])
        self.assertGreater(latest["offset"], 0)

    def test_chinese_log_offsets_preserve_multibyte_characters(self):
        script = self.make_script(
            "unicode_output.py",
            "import sys\nsys.stdout.buffer.write(('中文日志' * 80 + '\\n').encode('utf-8'))\nsys.stdout.buffer.flush()\n",
        )
        with patch.dict(os.environ, {"DC_TASK_OUTPUT_ENCODING": "utf-8"}):
            result = self.manager.start(self.command_for(script), self.root)
            finished = self.wait_for_status(result["task_id"])
        self.assertEqual(finished["status"], "completed")

        expected = "中文日志" * 80 + "\n"
        offset = 0
        chunks = []
        while offset < finished["stdout_bytes"]:
            part = self.manager.read_logs(
                result["task_id"],
                stream="stdout",
                offset=offset,
                max_bytes=5,
            )["streams"]["stdout"]
            self.assertGreater(part["next_offset"], offset)
            chunks.append(part["text"])
            offset = part["next_offset"]

        self.assertEqual("".join(chunks).replace("\r\n", "\n"), expected)

        misaligned = self.manager.read_logs(
            result["task_id"],
            stream="stdout",
            offset=1,
            max_bytes=12,
        )["streams"]["stdout"]
        self.assertEqual(misaligned["offset"], 3)

    def test_nonzero_exit_records_failure_and_final_output(self):
        script = self.make_script(
            "fail.py",
            "import sys\n"
            "print('BEFORE_FAILURE')\n"
            "print('EXPECTED_ERROR', file=sys.stderr)\n"
            "sys.exit(7)\n",
        )
        result = self.manager.start(self.command_for(script), self.root)
        finished = self.wait_for_status(result["task_id"])
        self.assertEqual(finished["status"], "failed")
        self.assertEqual(finished["exit_code"], 7)
        self.assertIn("BEFORE_FAILURE", finished["final_output"]["stdout"])
        self.assertIn("EXPECTED_ERROR", finished["final_output"]["stderr"])

    def test_stop_only_terminates_the_selected_task(self):
        script = self.make_script(
            "sleep.py",
            "import time\n"
            "print('SLEEPING', flush=True)\n"
            "time.sleep(60)\n",
        )
        command = self.command_for(script)
        first = self.manager.start(command, self.root)
        second = self.manager.start(command, self.root)
        self.wait_for_log(first["task_id"], "SLEEPING")
        self.wait_for_log(second["task_id"], "SLEEPING")

        stopped = self.manager.stop(first["task_id"])
        self.assertTrue(stopped["ok"], stopped)
        self.assertTrue(stopped["stopped"], stopped)
        self.assertEqual(stopped["status"], "stopped")

        other = self.manager.get_status(second["task_id"])
        self.assertEqual(other["status"], "running")
        self.assertTrue(other["process_running"])

        stopped_other = self.manager.stop(second["task_id"])
        self.assertTrue(stopped_other["ok"], stopped_other)
        self.assertTrue(stopped_other["stopped"], stopped_other)

    def test_task_log_storage_is_lazy_until_first_task(self):
        self.assertIsNone(self.manager._temporary_logs)
        self.assertIsNone(self.manager._log_root)
        self.manager.close()
        self.assertIsNone(self.manager._temporary_logs)
        self.assertIsNone(self.manager._log_root)

    def test_close_stops_active_task_and_cleans_log_directory(self):
        script = self.make_script(
            "close_active.py",
            "import time\n"
            "print('CLOSE_ACTIVE', flush=True)\n"
            "time.sleep(60)\n",
        )
        result = self.manager.start(self.command_for(script), self.root)
        self.wait_for_log(result["task_id"], "CLOSE_ACTIVE")
        log_root = self.manager._log_root
        process = self.manager._get_record(result["task_id"])["process"]
        self.manager.close()
        self.assertIsNotNone(process.poll())
        self.assertFalse(log_root.exists())
        self.assertIsNone(self.manager._temporary_logs)
        self.assertIsNone(self.manager._log_root)

    def test_multiple_tasks_run_and_complete_independently(self):
        task_ids = []
        for index in range(4):
            script = self.make_script(
                "parallel_%d.py" % index,
                "import time\n"
                "time.sleep(0.25)\n"
                "print('PARALLEL_TASK_%d')\n" % index,
            )
            result = self.manager.start(self.command_for(script), self.root)
            self.assertTrue(result["ok"], result)
            task_ids.append(result["task_id"])

        self.assertEqual(len(set(task_ids)), 4)
        for index, task_id in enumerate(task_ids):
            finished = self.wait_for_status(task_id)
            self.assertEqual(finished["status"], "completed")
            self.assertIn(
                "PARALLEL_TASK_%d" % index,
                finished["final_output"]["stdout"],
            )

        self.assertEqual(len(self.manager.list_tasks()), 4)

    def test_agent_requires_local_approval_and_exposes_task_controls(self):
        agent = Agent(self.root, state_dir=self.root / 'agent-state')
        script = self.make_script(
            "agent_task.py",
            "print('AGENT_TASK_OK', flush=True)\n",
        )
        command = self.command_for(script)
        try:
            with patch("agent.approve", return_value=False):
                denied = agent.execute(
                    "start_background_task", {"command": command}
                )
            self.assertFalse(denied["ok"])
            self.assertEqual(denied["error"], "Operator did not approve")

            with patch("agent.approve", return_value=True):
                started = agent.execute(
                    "start_background_task",
                    {"command": command, "cwd": "."},
                )
            self.assertTrue(started["ok"], started)
            task_id = started["task_id"]

            listed = agent.execute("list_tasks", {})
            self.assertEqual(len(listed["tasks"]), 1)
            self.assertEqual(listed["tasks"][0]["task_id"], task_id)

            deadline = time.monotonic() + 10
            status = agent.execute("get_task_status", {"task_id": task_id})
            while status["status"] not in TERMINAL_STATES and time.monotonic() < deadline:
                time.sleep(0.05)
                status = agent.execute("get_task_status", {"task_id": task_id})
            self.assertEqual(status["status"], "completed")
            self.assertEqual(status["exit_code"], 0)

            logs = agent.execute(
                "read_task_logs",
                {"task_id": task_id, "stream": "stdout", "tail": True},
            )
            self.assertIn("AGENT_TASK_OK", logs["streams"]["stdout"]["text"])

            invalid_cwd = agent.execute(
                "start_background_task",
                {"command": command, "cwd": ".."},
            )
            self.assertFalse(invalid_cwd["ok"])
        finally:
            agent.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
