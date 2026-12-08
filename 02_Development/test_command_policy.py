import subprocess
import tempfile
import unittest
from pathlib import Path

from agent import execute_readonly_git_chain


class ReadOnlyGitPolicyTests(unittest.TestCase):
    def make_repo(self):
        temp = tempfile.TemporaryDirectory()
        root = Path(temp.name)
        subprocess.run(["git", "init", "-q"], cwd=root, check=True)
        return temp, root

    def test_allows_fixed_read_only_git_chain_without_shell(self):
        temp, root = self.make_repo()
        self.addCleanup(temp.cleanup)
        result = execute_readonly_git_chain(
            "git status --short --branch && git branch --show-current",
            root,
            10,
        )
        self.assertIsNotNone(result)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["approval"], "read_only_allowlist")

    def test_rejects_arbitrary_command_in_chain(self):
        temp, root = self.make_repo()
        self.addCleanup(temp.cleanup)
        result = execute_readonly_git_chain(
            "git status --short --branch && whoami",
            root,
            10,
        )
        self.assertIsNone(result)

    def test_rejects_shell_injection_and_mutating_git(self):
        temp, root = self.make_repo()
        self.addCleanup(temp.cleanup)
        for command in (
            "git status --short --branch & whoami",
            "git status --short --branch && git reset --hard",
            "git status --short --branch && echo x > marker.txt",
            "git status --short --branch; whoami",
        ):
            with self.subTest(command=command):
                self.assertIsNone(execute_readonly_git_chain(command, root, 10))

    def test_rejects_cd_outside_workspace(self):
        temp, root = self.make_repo()
        self.addCleanup(temp.cleanup)
        result = execute_readonly_git_chain(
            'cd /d "C:\\\\" && git status --short --branch',
            root,
            10,
        )
        self.assertIsNone(result)


if __name__ == "__main__":
    unittest.main(verbosity=2)
