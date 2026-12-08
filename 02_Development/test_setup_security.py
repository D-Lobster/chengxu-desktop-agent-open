import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class SetupCredentialIsolation(unittest.TestCase):
    def test_role_credentials_are_separated_and_stable(self):
        source_setup = Path(__file__).with_name("setup.py")
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            setup_copy = root / "setup.py"
            shutil.copy2(source_setup, setup_copy)

            subprocess.run(
                [sys.executable, str(setup_copy)],
                cwd=root,
                check=True,
                capture_output=True,
                text=True,
            )

            secrets_dir = root / "local-secrets"
            relay = (secrets_dir / "relay.cmd").read_text(encoding="ascii")
            agent_a = (secrets_dir / "agent-a.cmd").read_text(encoding="ascii")
            agent_b = (secrets_dir / "agent-b.cmd").read_text(encoding="ascii")
            client = (secrets_dir / "client.cmd").read_text(encoding="ascii")

            def value(text, key):
                match = re.search(r'^set "' + re.escape(key) + r'=(.*)"$', text, re.M)
                self.assertIsNotNone(match, key)
                return match.group(1)

            device_tokens = json.loads(value(relay, "DC_DEVICE_TOKENS"))
            client_token = value(relay, "DC_CLIENT_TOKEN")
            token_a = value(agent_a, "DC_AGENT_TOKEN")
            token_b = value(agent_b, "DC_AGENT_TOKEN")

            self.assertEqual(device_tokens["device-a"], token_a)
            self.assertEqual(device_tokens["device-b"], token_b)
            self.assertEqual(value(client, "DC_CLIENT_TOKEN"), client_token)
            self.assertEqual(len({token_a, token_b, client_token}), 3)

            self.assertNotIn("DC_AGENT_TOKEN", relay)
            self.assertNotIn("DC_DEVICE_TOKENS", agent_a)
            self.assertNotIn("DC_CLIENT_TOKEN", agent_a)
            self.assertNotIn("DC_DEVICE_TOKENS", agent_b)
            self.assertNotIn("DC_CLIENT_TOKEN", agent_b)
            self.assertNotIn("DC_DEVICE_TOKENS", client)
            self.assertNotIn("DC_AGENT_TOKEN", client)

            before = (token_a, token_b, client_token)
            subprocess.run(
                [sys.executable, str(setup_copy)],
                cwd=root,
                check=True,
                capture_output=True,
                text=True,
            )
            relay_after = (secrets_dir / "relay.cmd").read_text(encoding="ascii")
            agent_a_after = (secrets_dir / "agent-a.cmd").read_text(encoding="ascii")
            agent_b_after = (secrets_dir / "agent-b.cmd").read_text(encoding="ascii")
            client_after = (secrets_dir / "client.cmd").read_text(encoding="ascii")
            after = (
                value(agent_a_after, "DC_AGENT_TOKEN"),
                value(agent_b_after, "DC_AGENT_TOKEN"),
                value(client_after, "DC_CLIENT_TOKEN"),
            )
            self.assertEqual(before, after)
            self.assertEqual(value(relay_after, "DC_CLIENT_TOKEN"), client_token)

    def test_launch_scripts_load_only_their_role_file(self):
        root = Path(__file__).parent
        expected = {
            "Start-Relay.cmd": "local-secrets\\relay.cmd",
            "Start-Agent-A.cmd": "local-secrets\\agent-a.cmd",
            "Start-Agent-B.cmd": "local-secrets\\agent-b.cmd",
            "Test-Remote.cmd": "local-secrets\\client.cmd",
        }
        for filename, config_path in expected.items():
            content = (root / filename).read_text(encoding="utf-8")
            self.assertIn(config_path, content)
            self.assertNotIn("local-tokens.cmd", content.lower())


if __name__ == "__main__":
    unittest.main(verbosity=2)
