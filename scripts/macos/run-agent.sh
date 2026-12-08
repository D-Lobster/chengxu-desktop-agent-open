#!/bin/zsh
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
CONFIG_DIR="$HOME/Library/Application Support/Chengxu"
CONFIG_FILE="$CONFIG_DIR/agent.env"
LOG_DIR="$HOME/Library/Logs/Chengxu"

if [[ ! -f "$CONFIG_FILE" ]]; then
  print -u2 "[Chengxu] Missing config: $CONFIG_FILE"
  exit 1
fi

# This file is created by install-agent.sh with mode 0600.
source "$CONFIG_FILE"

KEYCHAIN_SERVICE="com.dlobster.chengxu.agent.${DC_DEVICE_ID}"
DC_AGENT_TOKEN="$(/usr/bin/security find-generic-password -a "$USER" -s "$KEYCHAIN_SERVICE" -w 2>/dev/null)" || {
  print -u2 "[Chengxu] Agent credential is missing from Keychain: $KEYCHAIN_SERVICE"
  exit 1
}
if [[ ${#DC_AGENT_TOKEN} -lt 32 ]]; then
  print -u2 "[Chengxu] Keychain credential is invalid."
  exit 1
fi
export DC_AGENT_TOKEN
unset KEYCHAIN_SERVICE

mkdir -p "$LOG_DIR"
exec "$PYTHON_BIN" "$REPO_ROOT/02_Development/agent.py" \
  --device "$DC_DEVICE_ID" \
  --server "$DC_SERVER" \
  --root "$DC_WORKSPACE" \
  --log "$LOG_DIR/agent-${DC_DEVICE_ID}.log"
