#!/bin/zsh
set -euo pipefail

CONFIG_FILE="$HOME/Library/Application Support/Chengxu/agent.env"
DEVICE_ID="device-b"
if [[ -f "$CONFIG_FILE" ]]; then
  source "$CONFIG_FILE"
fi

LABEL="com.dlobster.chengxu.agent.${DEVICE_ID}"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
launchctl bootout "gui/$(id -u)" "$PLIST" >/dev/null 2>&1 || true
rm -f "$PLIST"

print "Chengxu macOS Agent LaunchAgent stopped and removed."
print "Workspace, configuration, logs, and Keychain credential were left intact."
print "To remove the credential explicitly, run:"
print "  swift scripts/macos/keychain-helper.swift delete com.dlobster.chengxu.agent.${DEVICE_ID} $USER"
