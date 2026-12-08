import json
import secrets
from pathlib import Path

base = Path(__file__).resolve().parent
secret_dir = base / "local-secrets"
secret_dir.mkdir(exist_ok=True)

secret_paths = {
    "relay": secret_dir / "relay.cmd",
    "agent_a": secret_dir / "agent-a.cmd",
    "agent_b": secret_dir / "agent-b.cmd",
    "client": secret_dir / "client.cmd",
}

# Preserve an existing complete credential set. If any role file is missing,
# rotate the entire local-demo set so the Relay and all clients stay consistent.
if not all(path.is_file() for path in secret_paths.values()):
    device_tokens = {
        "device-a": secrets.token_hex(32),
        "device-b": secrets.token_hex(32),
    }
    client_token = secrets.token_hex(32)
    agent_a_token = device_tokens["device-a"]
    agent_b_token = device_tokens["device-b"]

    payloads = {
        "relay": (
            '@echo off\n'
            f'set "DC_DEVICE_TOKENS={json.dumps(device_tokens, separators=(",", ":"))}"\n'
            f'set "DC_CLIENT_TOKEN={client_token}"\n'
        ),
        "agent_a": f'@echo off\nset "DC_AGENT_TOKEN={agent_a_token}"\n',
        "agent_b": f'@echo off\nset "DC_AGENT_TOKEN={agent_b_token}"\n',
        "client": f'@echo off\nset "DC_CLIENT_TOKEN={client_token}"\n',
    }

    staged = []
    for role, content in payloads.items():
        temp_path = secret_dir / (role + ".cmd.tmp")
        temp_path.write_text(content, encoding="ascii")
        staged.append((temp_path, secret_paths[role]))

    for temp_path, final_path in staged:
        temp_path.replace(final_path)

for name, message in (
    ("workspace", "Device A test file."),
    ("workspace-b", "Device B test file."),
):
    root = base / name
    root.mkdir(exist_ok=True)
    sample = root / "hello.txt"
    if not sample.exists():
        sample.write_text(message + "\n", encoding="utf-8")

print("Local demo initialized. Role-specific credentials are in local-secrets/.")
print("Do not upload or distribute local-secrets/.")
