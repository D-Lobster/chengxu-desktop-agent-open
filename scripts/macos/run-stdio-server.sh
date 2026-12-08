#!/bin/zsh
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
CONFIG_DIR="$HOME/Library/Application Support/Chengxu"
ENV_FILE="$CONFIG_DIR/agent.env"

if [[ ! -f "$ENV_FILE" ]]; then
  print -u2 "[Chengxu] Missing local MCP configuration: $ENV_FILE"
  exit 1
fi

source "$ENV_FILE"

# The tunnel runtime key is needed by tunnel-client only. Do not pass it into
# the local MCP server or the command-execution environment.
unset CONTROL_PLANE_API_KEY

if [[ ! -x "$PYTHON_BIN" || ! -f "$REPO_ROOT/02_Development/stdio_server.py" ]]; then
  print -u2 "[Chengxu] Python or local STDIO server is unavailable."
  exit 1
fi
if [[ ! -d "$WORKSPACE" ]]; then
  print -u2 "[Chengxu] Authorized Workspace no longer exists: $WORKSPACE"
  exit 1
fi

exec "$PYTHON_BIN" "$REPO_ROOT/02_Development/stdio_server.py" --root "$WORKSPACE"
