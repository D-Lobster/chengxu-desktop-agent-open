# Chengxu macOS Agent

The macOS Agent runs as a per-user LaunchAgent and registers with the existing Chengxu Relay. The Relay can remain bound to 127.0.0.1; use Tailscale Serve on the Windows host to provide a private HTTPS route to the tailnet.

## Requirements

- macOS with a logged-in graphical user session
- Python 3.10+
- Xcode Command Line Tools (Swift)
- Tailscale installed and signed in to the same tailnet as the Windows Relay host
- A device-specific DC_AGENT_TOKEN already registered in the Relay's DC_DEVICE_TOKENS

## Windows Relay host

After the Windows host is signed in to Tailscale and the local Relay is healthy on 127.0.0.1:8765, publish it only to the tailnet:

~~~powershell
tailscale serve --bg 8765
tailscale serve status
~~~

Use the HTTPS origin shown by Tailscale Serve as the Relay URL. Do not use Tailscale Funnel and do not expose TCP 8765 to the public internet.

The Windows Relay currently provisions device-a and device-b in its local demo credentials. For a first Mac enrollment, device-b can be used if it is not assigned to another computer. The matching token is stored in the Windows-only local-secrets/agent-b.cmd; do not commit or send that file. Enter the token locally when the Mac installer prompts.

## Install on macOS

From the repository root:

~~~zsh
zsh scripts/macos/install-agent.sh
~~~

The installer asks for:

- Device ID (default: device-b)
- Relay HTTPS origin from Tailscale Serve
- Authorized workspace (default: ~/Developer)
- Device-specific Agent token

The token is entered without echo and stored in the macOS Keychain using a small Swift helper. It is not written to the repository or the generated agent.env file. The LaunchAgent runs in the logged-in user's GUI session so approval dialogs can be displayed.

The installer creates:

- ~/Library/Application Support/Chengxu/agent.env (mode 0600; non-secret settings only)
- A Keychain generic-password item scoped to the current user
- ~/Library/LaunchAgents/com.dlobster.chengxu.agent.<device-id>.plist
- Logs under ~/Library/Logs/Chengxu/

## Verify

~~~zsh
launchctl print "gui/$(id -u)/com.dlobster.chengxu.agent.device-b"
tail -f "$HOME/Library/Logs/Chengxu/agent-device-b.log"
~~~

Then call list_devices through the existing Chengxu MCP connection and confirm that the selected device ID is online. Use list_directory on that device with path . to verify the authorized workspace.

## Uninstall

~~~zsh
zsh scripts/macos/uninstall-agent.sh
~~~

Uninstall stops and removes the LaunchAgent but leaves the workspace, configuration, logs, and Keychain credential intact. Remove the Keychain item only when intentionally retiring that device credential.

## Security boundaries

- The Agent token is stored in macOS Keychain with AfterFirstUnlockThisDeviceOnly.
- The authorized workspace is limited to the selected directory; do not authorize the entire home directory or /.
- File tools are constrained to the workspace. Shell commands are not an OS sandbox and still require local approval.
- Approval uses a native osascript dialog. The default action is Deny, the dialog times out, and missing GUI access or AppleScript errors fail closed.
- Session-wide approval is scoped to the current Agent process and resets when it exits.
- The Relay remains loopback-only. Tailscale Serve provides the private tailnet route; do not open the Relay port on the LAN or use Funnel.
