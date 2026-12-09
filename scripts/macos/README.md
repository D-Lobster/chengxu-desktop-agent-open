# Chengxu macOS Local MCP

macOS uses the same Chengxu MCP tool implementation, running locally through
OpenAI Secure MCP Tunnel. It does not connect to the Windows Relay and does not
require Tailscale, a public inbound port, or a LAN route to the Windows host.

## Architecture

```text
ChatGPT custom MCP connection (Mac)
              |
      OpenAI Secure MCP Tunnel
              |
       tunnel-client (macOS)
              |
       local STDIO process
              |
       02_Development/stdio_server.py
              |
       local Agent + native approval dialog
```

The Mac server reports the local device as `macos-local`. It has its own local
Workspace and task/evidence database. It does not appear as `device-b` in the
Windows Relay's `list_devices` response.

## Requirements

- macOS with a logged-in graphical user session
- Python 3.10+
- Xcode Command Line Tools (Swift)
- OpenAI Secure MCP Tunnel Runtime API Key with Tunnels Read + Use
- A Mac-specific Tunnel ID, created in OpenAI Platform and associated with the intended ChatGPT Workspace

Create and associate the Tunnel in OpenAI Platform before running the installer. The installer itself asks for the Tunnel ID, local Workspace path, and hidden Runtime API Key; it does not create the Platform Tunnel or choose the ChatGPT Workspace. See the complete [OpenAI registration guide](../../docs/OPENAI_SECURE_MCP_TUNNEL.md).

Install the official tunnel client:

```zsh
brew tap openai/tools
brew install openai/tools/tunnel-client
tunnel-client --version
```

The client needs outbound HTTPS to `api.openai.com:443`; no inbound listener is
opened. The local health endpoint binds only to `127.0.0.1:18088`.


## ChatGPT Web plan requirements

OpenAI currently documents full custom MCP support (including write/modify tools) for ChatGPT Business and Enterprise/Edu. Pro can connect custom MCP servers with read/fetch permissions only; Plus is not listed as supporting full custom MCP connections. This restriction is separate from local STDIO MCP configured in a supported ChatGPT Desktop host. Check the current account/workspace UI before promising Web write access.

## Install

From the repository root:

```zsh
zsh scripts/macos/install-agent.sh
```

The installer asks for:

- A Mac-specific Tunnel ID (`tunnel_...`; creation requires Tunnels Read + Manage)
- Association with the target Platform organization and ChatGPT Workspace
- Authorized Workspace (default: `~/Developer`)
- Runtime API Key (Tunnels Read + Use; hidden input; never paste it into ChatGPT)

If a Keychain credential already exists for the same Tunnel ID, the
installer offers to reuse it (press Enter) or replace it (enter `n`).

The API key is stored in the current user's macOS Keychain using
`AfterFirstUnlockThisDeviceOnly`. A stable helper binary is compiled into
`~/Library/Application Support/Chengxu/keychain-helper` and performs Keychain
store/read/delete operations. The key is not written to the profile or
environment file. The generated tunnel-client profile uses an environment
reference for the key.

The tunnel-client launcher reads the key into its own process environment.
Before starting `stdio_server.py`, `run-stdio-server.sh` removes
`CONTROL_PLANE_API_KEY`, so the local MCP process and shell tasks do not inherit
the tunnel runtime credential.

The installer runs `tunnel-client doctor --profile-file ... --explain` before
creating the LaunchAgent. It then creates:

- `~/Library/Application Support/Chengxu/agent.env` (non-secret settings, mode 0600)
- `~/Library/Application Support/Chengxu/tunnel-client.yaml` (mode 0600)
- A Keychain generic-password item scoped to the current user and Tunnel ID
- `~/Library/LaunchAgents/com.dlobster.chengxu.tunnel-client.plist`
- Logs under `~/Library/Logs/Chengxu/`

The LaunchAgent runs in the logged-in user's GUI session so native macOS
approval dialogs can appear. It starts at login and is restarted by launchd if
the process exits.

## Verify

```zsh
launchctl print "gui/$(id -u)/com.dlobster.chengxu.tunnel-client"
curl -fsS http://127.0.0.1:18088/readyz
tail -f "$HOME/Library/Logs/Chengxu/tunnel-client.stderr.log"
```

After the tunnel is connected, add a second custom MCP server in ChatGPT:

1. Open ChatGPT Plugins and choose **Add custom MCP server**.
2. Choose **Tunnel** as the connection type.
3. Select or paste the Mac-specific Tunnel ID.
4. Name it **Chengxu Mac** and create the plugin.
5. Refresh the plugin's tool list and test `list_devices`, `list_directory`,
   and a read-only `run_task` only if the local approval dialog is visible.

Keep the existing Windows Chengxu connection unchanged. Windows and Mac are two
separate local MCP endpoints under the same product and source repository.

## Uninstall

```zsh
zsh scripts/macos/uninstall-agent.sh
```

This stops and removes the LaunchAgent but leaves the Workspace, profile,
configuration, logs, and Keychain credential intact. Remove the credential
only when intentionally retiring the Mac Tunnel ID:

```zsh
"$HOME/Library/Application Support/Chengxu/keychain-helper" delete \
  com.dlobster.chengxu.tunnel.TUNNEL_ID "$USER"
```

## Security boundaries

- The Mac MCP server is local STDIO; it does not expose an HTTP MCP listener.
- OpenAI Secure MCP Tunnel initiates outbound HTTPS only.
- The Runtime API Key is stored in macOS Keychain and referenced through the process environment at runtime.
- The LaunchAgent runs as the logged-in user; do not install it as a system LaunchDaemon.
- File operations are constrained to the configured Workspace. This is not an OS sandbox.
- Shell commands and background task creation require the local three-choice macOS approval dialog. Deny, timeout, and missing GUI all fail closed.
- Session-wide approval is scoped to the current STDIO Agent process and resets when it exits.
- Never commit the Runtime API Key, Tunnel ID profile, generated settings, logs, or local databases.
