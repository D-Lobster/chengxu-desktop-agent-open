# Security Policy

## Reporting a vulnerability

Please do not publish credentials, tokens, private tunnel profiles, customer source code, or exploit details in public issues.

Use GitHub's private vulnerability reporting / Security Advisories for this repository. Include the affected version, platform, reproduction steps, and impact. Redact all credentials and personal data.

## Deployment guidance

- Keep the Relay bound to 127.0.0.1 unless a reviewed private transport is configured.
- For remote Agent connectivity, prefer Tailscale Serve within a controlled tailnet. Do not use Tailscale Funnel for the Relay.
- Never commit local-secrets, tunnel-profiles, DPAPI blobs, Keychain exports, runtime logs, SQLite state, or customer workspaces.
- Treat workspace boundaries as file-tool restrictions, not an OS-level sandbox. Shell commands still require local approval.
- Use a unique device token for each Agent and rotate tokens when a device is retired.
- Keep third-party Tunnel Client binaries outside the source repository.
