# Security Policy

## Reporting a vulnerability

Please do not publish credentials, tokens, private tunnel profiles, customer source code, or exploit details in public issues.

Use GitHub's private vulnerability reporting / Security Advisories for this repository. Include the affected version, platform, reproduction steps, and impact. Redact all credentials and personal data.

## Deployment guidance

- Keep the Windows Relay bound to 127.0.0.1:8765.
- For ChatGPT remote access, use the official OpenAI Secure MCP Tunnel client. Do not expose the local MCP endpoint directly to the public internet.
- Keep Runtime API Keys restricted to Tunnels Read + Use. Reserve Tunnels Manage and Admin API Keys for trusted tunnel administrators.
- Use separate Tunnel IDs and Runtime API Keys for Windows and macOS deployments.
- Store Windows Runtime API Keys with DPAPI and macOS Runtime API Keys in Keychain.
- Never commit local-secrets, real tunnel profiles, DPAPI blobs, Keychain exports, runtime logs, SQLite state, or customer workspaces.
- Treat workspace boundaries as file-tool restrictions, not an OS-level sandbox. Shell commands still require local approval.
- Use a unique local device/client token for each Agent and rotate tokens when a device is retired.
- Keep third-party Tunnel Client binaries outside the source repository.
- Preserve fail-closed local approval behavior: deny, timeout, and unavailable approval UI must not authorize a command.
