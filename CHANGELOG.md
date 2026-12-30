# Changelog

## v0.8.3 | Windows Tunnel

Windows 启动时依次采用 CHENGXU_HTTPS_PROXY、进程 HTTPS_PROXY / HTTP_PROXY、Windows 手动系统代理、直连。仅配置一个协议时同时用于 HTTP 和 HTTPS。支持 HTTP(S) 代理和按协议分开的地址。PAC 脚本及 WPAD 不自动解析，请指定 CHENGXU_HTTPS_PROXY。保留 NO_PROXY 并补充 localhost、127.0.0.1、::1。仅在 Tunnel 子进程中生效。

升级时一起更新 Chengxu-Manager.ps1、Start-Chengxu-Tunnel.ps1 和 Chengxu-Proxy.ps1。已运行的连接保持原路径，计划维护时重启 Manager 和 Tunnel 生效。Manager 显示 HTTPS 路径，连接前检查代理端口。失败时检查代理、网络超时、API Key 权限或 Tunnel ID。配置代理不可达时不会自动改为直连。可在独立 PowerShell 进程运行 powershell.exe -NoProfile -File .\02_Development\Start-Chengxu-Tunnel.ps1 -DoctorOnly 验证已有配置，不启动第二条隧道。

## Development snapshot

- Cross-platform Windows/macOS Agent and MCP Relay.
- macOS native approval dialog through AppleScript.
- macOS Keychain credential helper and per-user LaunchAgent installer.
- POSIX process-group lifecycle support and macOS workstation state directory.
- Windows / macOS / Linux CI test matrix.
- Private credentials, Tunnel profiles, baseline archives, and local handoff records excluded from the public source snapshot.

## 2026-12-09

- Document the complete OpenAI Secure MCP Tunnel registration and ChatGPT custom MCP connection flow for Windows and macOS.
- Add a safe Windows Tunnel profile example using environment references for both OpenAI Runtime API Key and the local Relay Authorization header.
- Clarify that Windows and macOS use separate Tunnel IDs and Runtime API Keys.
- Remove the unused Tailscale Serve helper; remote ChatGPT access uses OpenAI Secure MCP Tunnel.
- Update security guidance to match the current deployment architecture.

## 2026-12-09 follow-up

- Route loopback MCP requests directly instead of through system HTTP proxies, while retaining proxy support for remote Relay URLs.
- Strengthen the live HTTP service integration test with a forced proxy environment, direct loopback health checks, and server startup diagnostics.
- Defer creation of the proxy-aware remote opener until a non-loopback URL is used, so local-only Agent startup does not initialize system proxy discovery.
- Bind the loopback Relay without reverse-DNS lookup; the default HTTPServer path calls socket.getfqdn(), which can stall startup on some macOS runners.


## 2026-12-09 OpenAI onboarding

- Rewrite the repository README as a clear Windows/macOS entry point and link to a complete Chinese end-to-end OpenAI registration guide.
- Document Platform Organization and ChatGPT Workspace association, Tunnel ID, Runtime API Key permissions, correct full tunnel-client downloads, per-platform install, ChatGPT custom MCP creation, verification and troubleshooting.
- Prompt for the first Windows Runtime API Key in the visible Chengxu Manager before launching the Tunnel child process hidden; persist it with DPAPI CurrentUser.
- Add a Windows PowerShell parser check to cross-platform CI.

- Clarify that GitHub source is open source while Secure MCP Tunnel connections are private to each user's ChatGPT Workspace; document the current full-client CLI quickstart command.
