#!/bin/zsh
set -euo pipefail

CONFIG_DIR="$HOME/Library/Application Support/Chengxu"
ENV_FILE="$CONFIG_DIR/agent.env"
LABEL="com.dlobster.chengxu.tunnel-client"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"

TUNNEL_ID=""
if [[ -f "$ENV_FILE" ]]; then
  source "$ENV_FILE"
fi

launchctl bootout "gui/$(id -u)" "$PLIST" >/dev/null 2>&1 || true
rm -f "$PLIST"

print "Chengxu macOS Tunnel LaunchAgent stopped and removed."
print "The Workspace, profile, configuration, logs, and Keychain credential were left intact."
if [[ -n "$TUNNEL_ID" && -x "$CONFIG_DIR/keychain-helper" ]]; then
  print "To remove the Runtime API Key explicitly, run:"
  print "  \"$CONFIG_DIR/keychain-helper\" delete com.dlobster.chengxu.tunnel.$TUNNEL_ID $USER"
fi
