import io
import subprocess
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import agent
import stdio_server


class MacOSApprovalTests(unittest.TestCase):
    @patch("agent.subprocess.run")
    def test_one_time_approval(self, run):
        run.return_value = subprocess.CompletedProcess(
            args=["/usr/bin/osascript"], returncode=0, stdout="once\n", stderr=""
        )

        self.assertIs(agent._approve_macos("Run this command?"), True)

        command = run.call_args.args[0]
        options = run.call_args.kwargs
        self.assertEqual(command[0], "/usr/bin/osascript")
        self.assertEqual(Path(command[1]).name, "approval_dialog.applescript")
        self.assertEqual(command[2], "Run this command?")
        self.assertEqual(options["timeout"], 35)
        self.assertTrue(options["capture_output"])
        self.assertTrue(options["text"])
        self.assertFalse(options["check"])

    @patch("agent.subprocess.run")
    def test_session_approval(self, run):
        run.return_value = subprocess.CompletedProcess(
            args=["/usr/bin/osascript"], returncode=0, stdout="all\n", stderr=""
        )
        self.assertEqual(agent._approve_macos("Grant this session?"), "all")

    @patch("agent.subprocess.run")
    def test_cancel_or_unknown_choice_denies(self, run):
        run.return_value = subprocess.CompletedProcess(
            args=["/usr/bin/osascript"], returncode=0, stdout="deny\n", stderr=""
        )
        self.assertIs(agent._approve_macos("Run this command?"), False)

    @patch("agent.subprocess.run")
    def test_nonzero_osascript_exit_denies(self, run):
        run.return_value = subprocess.CompletedProcess(
            args=["/usr/bin/osascript"], returncode=1, stdout="", stderr="no GUI session"
        )
        self.assertIs(agent._approve_macos("Run this command?"), False)

    @patch("agent.subprocess.run", side_effect=subprocess.TimeoutExpired("osascript", 35))
    def test_dialog_timeout_denies(self, _run):
        self.assertIs(agent._approve_macos("Run this command?"), False)

    @patch("agent.subprocess.run", side_effect=FileNotFoundError("osascript"))
    def test_missing_osascript_denies(self, _run):
        self.assertIs(agent._approve_macos("Run this command?"), False)

    @patch("agent.subprocess.run")
    def test_prompt_is_bounded(self, run):
        run.return_value = subprocess.CompletedProcess(
            args=["/usr/bin/osascript"], returncode=0, stdout="once\n", stderr=""
        )
        agent._approve_macos("x" * 12000)
        command = run.call_args.args[0]
        self.assertEqual(len(command[2]), 10000)


    def test_approve_dispatches_to_macos_dialog(self):
        with patch("agent.os.name", "posix"), patch("agent.sys.platform", "darwin"), patch(
            "agent._approve_macos", return_value=True
        ) as mac_dialog:
            self.assertIs(agent.approve("macOS command"), True)
        mac_dialog.assert_called_once_with("macOS command")

    def test_macos_stdio_uses_native_approval_handler(self):
        fake_agent = Mock()
        stdin = io.TextIOWrapper(io.BytesIO(b""))
        with patch.object(stdio_server.os, "name", "posix"), patch.object(
            stdio_server.sys, "platform", "darwin"
        ), patch.object(stdio_server, "DEVICE_ID", "macos-local"), patch.object(
            stdio_server, "Agent", return_value=fake_agent
        ) as agent_factory, patch.object(stdio_server.sys, "stdin", stdin), patch.object(
            stdio_server.sys, "stdout", io.StringIO()
        ):
            stdio_server.serve(".", use_approval_dialog=True)

        self.assertIsNone(agent_factory.call_args.kwargs["approval_callback"])
        self.assertEqual(agent_factory.call_args.kwargs["device_id"], "macos-local")
        fake_agent.close.assert_called_once()



if __name__ == "__main__":
    unittest.main(verbosity=2)
