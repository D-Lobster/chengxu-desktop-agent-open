#!/bin/zsh
set -euo pipefail

if [[ "$(uname -s)" != "Darwin" ]]; then
  print -u2 "This installer only supports macOS."
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
KEYCHAIN_HELPER="$SCRIPT_DIR/keychain-helper.swift"
RUN_SCRIPT="$SCRIPT_DIR/run-agent.sh"
CONFIG_DIR="$HOME/Library/Application Support/Chengxu"
LOG_DIR="$HOME/Library/Logs/Chengxu"
LAUNCH_AGENT_DIR="$HOME/Library/LaunchAgents"

PYTHON_BIN="$(command -v python3 || true)"
if [[ -z "$PYTHON_BIN" ]]; then
  print -u2 "Python 3.10+ is required. Install Python 3 before continuing."
  exit 1
fi
"$PYTHON_BIN" -c 'import sys; assert sys.version_info >= (3, 10), "Python 3.10+ is required"'

if [[ ! -x /usr/bin/security || ! -x /usr/bin/osascript ]]; then
  print -u2 "Required macOS tools were not found (security / osascript)."
  exit 1
fi
if ! command -v swift >/dev/null 2>&1; then
  print -u2 "Swift is required for secure Keychain setup. Install Xcode Command Line Tools first."
  exit 1
fi

DEFAULT_DEVICE_ID="device-b"
DEFAULT_WORKSPACE="$HOME/Developer"

read -r "DEVICE_ID?Device ID [$DEFAULT_DEVICE_ID]: "
DEVICE_ID="${DEVICE_ID:-$DEFAULT_DEVICE_ID}"
case "$DEVICE_ID" in
  ""|*[!A-Za-z0-9._-]*)
    print -u2 "Device ID may contain only letters, numbers, dot, underscore, and hyphen."
    exit 1
    ;;
esac

read -r "SERVER?Relay HTTPS origin (Tailscale Serve URL): "
if [[ "$SERVER" != https://* ]]; then
  print -u2 "Use the HTTPS origin exposed by Tailscale Serve, for example https://windows-host.tailnet.ts.net."
  exit 1
fi
"$PYTHON_BIN" - "$SERVER" <<'PY'
import sys
from urllib.parse import urlsplit
url = urlsplit(sys.argv[1])
if url.scheme != "https" or not url.netloc or url.path not in ("", "/") or url.query or url.fragment:
    raise SystemExit("Relay URL must be a bare HTTPS origin without a path, query, or fragment.")
PY

read -r "WORKSPACE?Authorized workspace [$DEFAULT_WORKSPACE]: "
WORKSPACE="${WORKSPACE:-$DEFAULT_WORKSPACE}"
WORKSPACE="${WORKSPACE/#\~/$HOME}"
if [[ ! -d "$WORKSPACE" ]]; then
  print -u2 "Workspace does not exist: $WORKSPACE"
  exit 1
fi
WORKSPACE="$(cd "$WORKSPACE" && pwd -P)"

TAILSCALE_BIN="$(command -v tailscale || true)"
if [[ -z "$TAILSCALE_BIN" && -x "/Applications/Tailscale.app/Contents/MacOS/Tailscale" ]]; then
  TAILSCALE_BIN="/Applications/Tailscale.app/Contents/MacOS/Tailscale"
fi
if [[ -z "$TAILSCALE_BIN" ]]; then
  print -u2 "Tailscale is not installed. Install the official macOS app and sign in to the same tailnet as the Windows Relay host."
  exit 1
fi
if ! "$TAILSCALE_BIN" status >/dev/null 2>&1; then
  print -u2 "Tailscale is not connected. Sign in to the same tailnet as the Windows Relay host, then rerun this installer."
  exit 1
fi

KEYCHAIN_SERVICE="com.dlobster.chengxu.agent.${DEVICE_ID}"
PROMPT_FOR_TOKEN=1
if /usr/bin/security find-generic-password -a "$USER" -s "$KEYCHAIN_SERVICE" -w >/dev/null 2>&1; then
  read -r "REUSE_TOKEN?A Keychain token already exists for $DEVICE_ID. Reuse it? [Y/n]: "
  if [[ "$REUSE_TOKEN" != "n" && "$REUSE_TOKEN" != "N" ]]; then
    PROMPT_FOR_TOKEN=0
    print "Reusing the existing Keychain credential."
  fi
fi

if [[ "$PROMPT_FOR_TOKEN" == "1" ]]; then
  print
  print "Enter the device-specific DC_AGENT_TOKEN from the matching local-secrets Agent file on the Windows host."
  print "The token is read without echo and stored in macOS Keychain; it is not written to the project."
  read -r -s "AGENT_TOKEN?Agent token: "
  print
  if [[ ${#AGENT_TOKEN} -lt 32 || "$AGENT_TOKEN" == *[^0-9a-fA-F]* ]]; then
    unset AGENT_TOKEN
    print -u2 "The device token must contain at least 32 hexadecimal characters."
    exit 1
  fi

  printf '%s' "$AGENT_TOKEN" | swift "$KEYCHAIN_HELPER" store "$KEYCHAIN_SERVICE" "$USER"
  unset AGENT_TOKEN
fi

mkdir -p "$CONFIG_DIR" "$LOG_DIR" "$LAUNCH_AGENT_DIR"
chmod 700 "$CONFIG_DIR" "$LOG_DIR" "$LAUNCH_AGENT_DIR"

export DEVICE_ID SERVER WORKSPACE PYTHON_BIN CONFIG_DIR RUN_SCRIPT LOG_DIR LAUNCH_AGENT_DIR REPO_ROOT
"$PYTHON_BIN" <<'PY'
import os
import plistlib
import shlex
from pathlib import Path

device_id = os.environ["DEVICE_ID"]
label = f"com.dlobster.chengxu.agent.{device_id}"
config_dir = Path(os.environ["CONFIG_DIR"])
log_dir = Path(os.environ["LOG_DIR"])
launch_dir = Path(os.environ["LAUNCH_AGENT_DIR"])
run_script = Path(os.environ["RUN_SCRIPT"])

config = {
    "DC_DEVICE_ID": device_id,
    "DC_SERVER": os.environ["SERVER"],
    "DC_WORKSPACE": os.environ["WORKSPACE"],
    "PYTHON_BIN": os.environ["PYTHON_BIN"],
}
config_path = config_dir / "agent.env"
config_path.write_text(
    "".join(f"{key}={shlex.quote(value)}\n" for key, value in config.items()),
    encoding="utf-8",
)
config_path.chmod(0o600)

plist = {
    "Label": label,
    "ProgramArguments": ["/bin/zsh", str(run_script)],
    "RunAtLoad": True,
    "KeepAlive": True,
    "ThrottleInterval": 10,
    "StandardOutPath": str(log_dir / f"agent-{device_id}.stdout.log"),
    "StandardErrorPath": str(log_dir / f"agent-{device_id}.stderr.log"),
}
plist_path = launch_dir / f"{label}.plist"
with plist_path.open("wb") as handle:
    plistlib.dump(plist, handle)
plist_path.chmod(0o600)
print(f"Created {config_path}")
print(f"Created {plist_path}")
PY

chmod 700 "$RUN_SCRIPT" "$SCRIPT_DIR/uninstall-agent.sh"
LABEL="com.dlobster.chengxu.agent.${DEVICE_ID}"
PLIST="$LAUNCH_AGENT_DIR/$LABEL.plist"
plutil -lint "$PLIST"
launchctl bootout "gui/$(id -u)" "$PLIST" >/dev/null 2>&1 || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
launchctl kickstart -k "gui/$(id -u)/$LABEL"

print
print "Chengxu macOS Agent installed."
print "Device ID: $DEVICE_ID"
print "Workspace: $WORKSPACE"
print "Relay: $SERVER"
print "Logs: $LOG_DIR"
print "Check status with: launchctl print gui/$(id -u)/$LABEL"
