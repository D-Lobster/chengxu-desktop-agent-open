#!/bin/zsh
set -euo pipefail

CONFIG_DIR="$HOME/Library/Application Support/Chengxu"
ENV_FILE="$CONFIG_DIR/agent.env"

if [[ ! -f "$ENV_FILE" ]]; then
  print -u2 "[Chengxu] Missing configuration: $ENV_FILE"
  exit 1
fi

source "$ENV_FILE"

KEYCHAIN_SERVICE="com.dlobster.chengxu.tunnel.${TUNNEL_ID}"
CONTROL_PLANE_API_KEY="$("$KEYCHAIN_HELPER_BIN" read "$KEYCHAIN_SERVICE" "$USER" 2>/dev/null)" || {
  print -u2 "[Chengxu] Runtime API key is missing from macOS Keychain."
  exit 1
}
if [[ ${#CONTROL_PLANE_API_KEY} -lt 32 ]]; then
  print -u2 "[Chengxu] Runtime API key in Keychain is invalid."
  exit 1
fi

export CONTROL_PLANE_API_KEY
unset KEYCHAIN_SERVICE

exec "$TUNNEL_CLIENT_BIN" run --profile-file "$PROFILE_FILE"
