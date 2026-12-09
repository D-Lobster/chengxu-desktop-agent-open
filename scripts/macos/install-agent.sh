#!/bin/zsh
set -euo pipefail
umask 077

if [[ "$(uname -s)" != "Darwin" ]]; then
  print -u2 "This installer only supports macOS."
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
STDIO_SERVER="$REPO_ROOT/02_Development/stdio_server.py"
KEYCHAIN_HELPER="$SCRIPT_DIR/keychain-helper.swift"
RUN_SCRIPT="$SCRIPT_DIR/run-agent.sh"
RUN_STDIO_SCRIPT="$SCRIPT_DIR/run-stdio-server.sh"
CONFIG_DIR="$HOME/Library/Application Support/Chengxu"
LOG_DIR="$HOME/Library/Logs/Chengxu"
LAUNCH_AGENT_DIR="$HOME/Library/LaunchAgents"
PROFILE_FILE="$CONFIG_DIR/tunnel-client.yaml"
KEYCHAIN_HELPER_BIN="$CONFIG_DIR/keychain-helper"
LABEL="com.dlobster.chengxu.tunnel-client"

PYTHON_BIN="$(command -v python3 || true)"
TUNNEL_CLIENT_BIN="$(command -v tunnel-client || true)"
SWIFTC_BIN="$(command -v swiftc || true)"

if [[ -z "$PYTHON_BIN" ]]; then
  print -u2 "Python 3.10+ is required."
  exit 1
fi
"$PYTHON_BIN" -c 'import sys; assert sys.version_info >= (3, 10), "Python 3.10+ is required"'

if [[ -z "$TUNNEL_CLIENT_BIN" ]] && command -v brew >/dev/null 2>&1; then
  BREW_PREFIX="$(brew --prefix tunnel-client 2>/dev/null || true)"
  if [[ -n "$BREW_PREFIX" && -x "$BREW_PREFIX/bin/tunnel-client" ]]; then
    TUNNEL_CLIENT_BIN="$BREW_PREFIX/bin/tunnel-client"
  fi
fi
if [[ -z "$TUNNEL_CLIENT_BIN" ]]; then
  print -u2 "OpenAI tunnel-client is not installed."
  print -u2 "Install it with: brew install openai/tools/tunnel-client"
  exit 1
fi
if [[ ! -f "$STDIO_SERVER" ]]; then
  print -u2 "Chengxu STDIO server not found: $STDIO_SERVER"
  exit 1
fi
if [[ ! -x /usr/bin/security || ! -x /usr/bin/osascript ]]; then
  print -u2 "Required macOS tools were not found (security / osascript)."
  exit 1
fi
if [[ -z "$SWIFTC_BIN" ]]; then
  print -u2 "Swift compiler is required for secure Keychain setup. Install Xcode Command Line Tools first."
  exit 1
fi

print
print "Chengxu macOS local MCP setup"
print "This Mac will run the local STDIO MCP server through its own OpenAI Secure MCP Tunnel."
print "It does not join the Windows Relay's device list."
print

read -r "TUNNEL_ID?Mac Tunnel ID: "
"$PYTHON_BIN" - "$TUNNEL_ID" <<'PY'
import re
import sys
if not re.fullmatch(r"tunnel_[a-z0-9]{32}", sys.argv[1]):
    raise SystemExit("Tunnel ID must match tunnel_<32 lowercase letters or digits>.")
PY

DEFAULT_WORKSPACE="$HOME/Developer"
read -r "WORKSPACE?Authorized workspace [$DEFAULT_WORKSPACE]: "
WORKSPACE="${WORKSPACE:-$DEFAULT_WORKSPACE}"
WORKSPACE="${WORKSPACE/#\~/$HOME}"
if [[ ! -d "$WORKSPACE" ]]; then
  print -u2 "Workspace does not exist: $WORKSPACE"
  exit 1
fi
WORKSPACE="$(cd "$WORKSPACE" && pwd -P)"

mkdir -p "$CONFIG_DIR" "$LOG_DIR" "$LAUNCH_AGENT_DIR"
chmod 700 "$CONFIG_DIR" "$LOG_DIR" "$LAUNCH_AGENT_DIR"

# Keep one stable Keychain helper path so reinstallations use the same
# executable identity for credential reads.
if [[ ! -x "$KEYCHAIN_HELPER_BIN" || "$KEYCHAIN_HELPER" -nt "$KEYCHAIN_HELPER_BIN" ]]; then
  "$SWIFTC_BIN" -O -o "$KEYCHAIN_HELPER_BIN.tmp" "$KEYCHAIN_HELPER"
  chmod 700 "$KEYCHAIN_HELPER_BIN.tmp"
  mv -f "$KEYCHAIN_HELPER_BIN.tmp" "$KEYCHAIN_HELPER_BIN"
fi

KEYCHAIN_SERVICE="com.dlobster.chengxu.tunnel.${TUNNEL_ID}"
PROMPT_FOR_KEY=1
if "$KEYCHAIN_HELPER_BIN" read "$KEYCHAIN_SERVICE" "$USER" >/dev/null 2>&1; then
  read -r "REUSE_KEY?A Runtime API Key already exists for this Tunnel ID. Reuse it? [Y/n]: "
  if [[ "$REUSE_KEY" != "n" && "$REUSE_KEY" != "N" ]]; then
    PROMPT_FOR_KEY=0
    print "Reusing the existing Keychain credential."
  fi
fi

if [[ "$PROMPT_FOR_KEY" == "1" ]]; then
  print
  print "Enter a Runtime API Key with Tunnels Read + Use permission."
  print "The key is entered without echo and stored only in macOS Keychain."
  read -r -s "API_KEY?Runtime API Key: "
  print
  if [[ ${#API_KEY} -lt 32 || "$API_KEY" == *[[:space:]]* ]]; then
    unset API_KEY
    print -u2 "The Runtime API Key is empty or has an invalid format."
    exit 1
  fi
  printf '%s' "$API_KEY" | "$KEYCHAIN_HELPER_BIN" store "$KEYCHAIN_SERVICE" "$USER" >/dev/null
  unset API_KEY
fi

export TUNNEL_ID WORKSPACE PYTHON_BIN TUNNEL_CLIENT_BIN PROFILE_FILE KEYCHAIN_HELPER_BIN RUN_SCRIPT RUN_STDIO_SCRIPT LOG_DIR LAUNCH_AGENT_DIR LABEL
"$PYTHON_BIN" <<'PY'
import json
import os
import plistlib
import shlex
from pathlib import Path

tunnel_id = os.environ["TUNNEL_ID"]
workspace = os.environ["WORKSPACE"]
python_bin = os.environ["PYTHON_BIN"]
tunnel_client_bin = os.environ["TUNNEL_CLIENT_BIN"]
profile_file = Path(os.environ["PROFILE_FILE"])
run_script = Path(os.environ["RUN_SCRIPT"])
run_stdio_script = Path(os.environ["RUN_STDIO_SCRIPT"])
log_dir = Path(os.environ["LOG_DIR"])
launch_dir = Path(os.environ["LAUNCH_AGENT_DIR"])
label = os.environ["LABEL"]

command = " ".join(shlex.quote(item) for item in (
    "/bin/zsh", str(run_stdio_script)
))

profile = f"""config_version: 1
control_plane:
  base_url: "https://api.openai.com"
  tunnel_id: {json.dumps(tunnel_id)}
  api_key: "env:CONTROL_PLANE_API_KEY"
health:
  listen_addr: "127.0.0.1:18088"
admin_ui:
  open_browser: false
log:
  level: info
  format: json
mcp:
  commands:
    - channel: main
      command: {json.dumps(command)}
"""
profile_file.write_text(profile, encoding="utf-8")
profile_file.chmod(0o600)

settings = {
    "TUNNEL_ID": tunnel_id,
    "WORKSPACE": workspace,
    "PYTHON_BIN": python_bin,
    "TUNNEL_CLIENT_BIN": tunnel_client_bin,
    "PROFILE_FILE": str(profile_file),
    "KEYCHAIN_HELPER_BIN": os.environ["KEYCHAIN_HELPER_BIN"],
}
env_file = profile_file.parent / "agent.env"
env_file.write_text(
    "".join(f"{key}={shlex.quote(value)}\n" for key, value in settings.items()),
    encoding="utf-8",
)
env_file.chmod(0o600)

plist = {
    "Label": label,
    "ProgramArguments": ["/bin/zsh", str(run_script)],
    "RunAtLoad": True,
    "KeepAlive": True,
    "ThrottleInterval": 10,
    "StandardOutPath": str(log_dir / "tunnel-client.stdout.log"),
    "StandardErrorPath": str(log_dir / "tunnel-client.stderr.log"),
}
plist_path = launch_dir / f"{label}.plist"
with plist_path.open("wb") as handle:
    plistlib.dump(plist, handle)
plist_path.chmod(0o600)

print(f"Created {profile_file}")
print(f"Created {env_file} (non-secret settings only)")
print(f"Created {plist_path}")
PY

chmod 700 "$RUN_SCRIPT" "$RUN_STDIO_SCRIPT" "$SCRIPT_DIR/uninstall-agent.sh"
plutil -lint "$LAUNCH_AGENT_DIR/$LABEL.plist"

CONTROL_PLANE_API_KEY="$("$KEYCHAIN_HELPER_BIN" read "$KEYCHAIN_SERVICE" "$USER")"
export CONTROL_PLANE_API_KEY
print
print "Validating Runtime API Key access to the selected Tunnel..."
if ! env -u OPENAI_ADMIN_KEY -u OPENAI_API_KEY "$TUNNEL_CLIENT_BIN" admin tunnels get "$TUNNEL_ID" --json >/dev/null 2>&1; then
  unset CONTROL_PLANE_API_KEY
  print -u2 "Runtime API Key validation failed. Create a Restricted Runtime API Key with Tunnels Read + Use for this Tunnel, then rerun this installer and choose 'n' when asked to reuse the existing Keychain credential. No LaunchAgent was started."
  exit 1
fi
print "Runtime API Key can read the selected Tunnel."
print
print "Validating tunnel profile and local STDIO MCP..."
if ! "$TUNNEL_CLIENT_BIN" doctor --profile-file "$PROFILE_FILE" --explain; then
  unset CONTROL_PLANE_API_KEY
  print -u2 "Tunnel validation failed. Configuration and Keychain item were retained; no LaunchAgent was started."
  exit 1
fi
unset CONTROL_PLANE_API_KEY

launchctl bootout "gui/$(id -u)" "$LAUNCH_AGENT_DIR/$LABEL.plist" >/dev/null 2>&1 || true
launchctl bootstrap "gui/$(id -u)" "$LAUNCH_AGENT_DIR/$LABEL.plist"
launchctl kickstart -k "gui/$(id -u)/$LABEL"

READY=0
for _ in {1..30}; do
  if /usr/bin/curl -fsS "http://127.0.0.1:18088/readyz" >/dev/null 2>&1; then
    READY=1
    break
  fi
  sleep 1
done

print
print "Chengxu macOS local MCP LaunchAgent started."
print "Tunnel ID: $TUNNEL_ID"
print "Workspace: $WORKSPACE"
print "Status: launchctl print gui/$(id -u)/$LABEL"
print "Logs: $LOG_DIR/tunnel-client.stdout.log and tunnel-client.stderr.log"
if [[ "$READY" -eq 1 ]]; then
  print "Tunnel readiness: READY (127.0.0.1:18088/readyz)"
else
  print -u2 "Tunnel readiness was not confirmed within 30 seconds. The LaunchAgent remains running; inspect the logs before connecting ChatGPT."
  tail -n 40 "$LOG_DIR/tunnel-client.stderr.log" 2>/dev/null || true
  exit 2
fi
