# Chengxu macOS Local MCP

macOS uses the shared Chengxu MCP implementation through a local STDIO server started by OpenAI Secure MCP Tunnel. It does not connect to the Windows Relay, does not require Tailscale, and does not expose a public inbound port.

## Start here

**Follow the single source of truth for end-to-end setup:**

[Chengxu Desktop Agent：从零连接 ChatGPT](../../docs/OPENAI_SECURE_MCP_TUNNEL.md)

That guide covers OpenAI Platform registration, organization/workspace association, tunnel permissions, Runtime API Key creation, Homebrew installation, macOS installation, ChatGPT plugin creation, validation, and troubleshooting.

## macOS requirements

- macOS, Intel or Apple Silicon
- Python 3.10+
- Homebrew
- Xcode Command Line Tools (`swiftc`)
- A Mac-specific Tunnel ID associated with the intended Platform Organization and ChatGPT Workspace
- A Restricted Runtime API Key with Tunnels Read + Use

The installer does not create the Platform Tunnel or choose the ChatGPT Workspace. Create and associate the Tunnel in OpenAI Platform first.

## Install the official tunnel client

Use the supported Homebrew formula:

```zsh
brew install openai/tools/tunnel-client
tunnel-client --version
```

## Install Chengxu Mac Agent

From the repository root:

```zsh
zsh scripts/macos/install-agent.sh
```

The installer asks for:

- Mac-specific Tunnel ID
- Authorized Workspace (default: `~/Developer`)
- Runtime API Key (hidden input)

It stores the Runtime API Key in the current user's macOS Keychain, creates the local STDIO tunnel profile, validates access with `tunnel-client doctor`, and installs a LaunchAgent.

## Verify

```zsh
launchctl print "gui/$(id -u)/com.dlobster.chengxu.tunnel-client"
curl -fsS http://127.0.0.1:18088/readyz
tail -f "$HOME/Library/Logs/Chengxu/tunnel-client.stderr.log"
```

The ChatGPT plugin must use the same Mac Tunnel ID. In ChatGPT Web, add a custom MCP server with Connection set to Tunnel and name it `Chengxu Mac`.

The Mac reports the local device as `macos-local`. It does not appear as `device-b` in the Windows Relay's device list.

## Uninstall

```zsh
zsh scripts/macos/uninstall-agent.sh
```

This removes the LaunchAgent but leaves the Workspace, local configuration, logs, and Keychain credential intact.

## Security boundaries

- Mac MCP uses local STDIO; it does not expose an HTTP MCP listener.
- OpenAI Secure MCP Tunnel initiates outbound HTTPS only.
- Runtime API Key is stored in macOS Keychain.
- LaunchAgent runs in the logged-in user's GUI session so native approval dialogs can appear; do not install it as a system LaunchDaemon.
- File operations are constrained to the configured Workspace. This is not an OS sandbox.
- Shell commands and background task creation require the local three-choice macOS approval dialog. Deny, timeout, and missing GUI all fail closed.
- Never commit Runtime API Keys, real Tunnel profiles, generated settings, logs, or local databases.