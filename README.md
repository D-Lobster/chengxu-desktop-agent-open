# 承序 · 本机执行器

## v0.8.3 | Windows Tunnel

Windows 启动时依次采用 CHENGXU_HTTPS_PROXY、进程 HTTPS_PROXY / HTTP_PROXY、Windows 手动系统代理、直连。仅配置一个协议时同时用于 HTTP 和 HTTPS。支持 HTTP(S) 代理和按协议分开的地址。PAC 脚本及 WPAD 不自动解析，请指定 CHENGXU_HTTPS_PROXY。保留 NO_PROXY 并补充 localhost、127.0.0.1、::1。仅在 Tunnel 子进程中生效。

升级时一起更新 Chengxu-Manager.ps1、Start-Chengxu-Tunnel.ps1 和 Chengxu-Proxy.ps1。已运行的连接保持原路径，计划维护时重启 Manager 和 Tunnel 生效。Manager 显示 HTTPS 路径，连接前检查代理端口。失败时检查代理、网络超时、API Key 权限或 Tunnel ID。配置代理不可达时不会自动改为直连。可在独立 PowerShell 进程运行 powershell.exe -NoProfile -File .\02_Development\Start-Chengxu-Tunnel.ps1 -DoctorOnly 验证已有配置，不启动第二条隧道。

**Chengxu Desktop Agent** 是一套跨平台本机研发执行器。ChatGPT 通过 MCP 工具访问用户授权的本机 Workspace，读取和修改文件、执行命令、管理后台任务，并维护项目与研发证据。

> **第一次安装请先看：** [从零连接 ChatGPT：OpenAI 注册、Windows / macOS 安装与 MCP 插件配置](docs/OPENAI_SECURE_MCP_TUNNEL.md)
>
> 这份手册按实际操作顺序编写：先创建 OpenAI Tunnel，再安装本机 Agent，最后在 ChatGPT 添加自定义 MCP 插件。不要只按代码目录猜启动方式。

## 这是什么？需要安装哪几样？

它不是一个上传到 ChatGPT 就能直接运行的 ZIP 插件。完整链路由三部分组成：

1. **Chengxu Desktop Agent**：运行在你的 Windows 或 Mac 上，实际访问本机文件和执行任务。
2. **OpenAI Secure MCP Tunnel**：运行在同一台电脑上的官方连接客户端，主动通过 HTTPS 连接 OpenAI，不需要把本机 MCP 服务暴露到公网。
3. **ChatGPT 自定义 MCP 插件**：在 ChatGPT Web 中创建的私有连接入口，选择对应的 Tunnel 后即可调用本机工具。它不会自动发布到 GPT Store 或公共插件目录；每个使用者都要在自己的 Workspace 创建连接。

```text
ChatGPT Web
    |
    | 选择 Chengxu Windows 或 Chengxu Mac
    |
OpenAI Secure MCP Tunnel
    |
    | 本机 tunnel-client 主动建立 HTTPS 出站连接
    |
本机 Chengxu MCP
    |
    +-- Windows：HTTP Relay -> Agent
    |
    +-- macOS：STDIO Server -> Agent
    |
用户授权的 Workspace
```

**只使用一台电脑时，只安装对应平台即可。** 如果 Windows 和 Mac 都要连接 ChatGPT，需要创建两个独立 Tunnel，并在 ChatGPT 中分别添加两个插件。不要让 Windows 与 Mac 共用同一个 Tunnel ID。

## 选择平台

| 项目 | Windows 版本 | macOS 版本 |
|---|---|---|
| MCP 接入 | HTTP MCP Relay | STDIO MCP |
| 本机 MCP 地址 | `127.0.0.1:8765/mcp` | 本地 `stdio_server.py` 子进程 |
| OpenAI Tunnel 健康检查 | `127.0.0.1:8088` | `127.0.0.1:18088` |
| Runtime API Key 保存 | Windows DPAPI（当前用户） | macOS Keychain |
| 启动管理 | Chengxu-Manager.ps1 | LaunchAgent |
| 默认 Workspace | `%USERPROFILE%\Developer` | `~/Developer` |
| ChatGPT 插件名称建议 | Chengxu Windows | Chengxu Mac |

两种平台共用同一套 MCP 工具实现，但本机 Agent、授权方式和 MCP 传输方式相互独立。

## 开始安装

**先完成 OpenAI 注册，再安装本机版本。** 完整步骤、权限解释、下载文件选择、ChatGPT 插件创建和故障排查都在：

[docs/OPENAI_SECURE_MCP_TUNNEL.md](docs/OPENAI_SECURE_MCP_TUNNEL.md)

### Windows 快速入口

前置条件：Windows 10/11、Python 3.10+、Python Launcher（`py`）、Git，以及 OpenAI Platform 创建的 Windows Tunnel ID 和 Restricted Runtime API Key。

1. 下载本仓库并解压，或执行：

```powershell
git clone https://github.com/D-Lobster/chengxu-desktop-agent-open.git
cd chengxu-desktop-agent-open
```

2. 从 [OpenAI tunnel-client Releases](https://github.com/openai/tunnel-client/releases/latest) 下载 **完整客户端**。Intel / AMD 64 位 Windows 选择 `tunnel-client-v<版本>-windows-amd64.zip`；Windows ARM 设备选择 `windows-arm64`。不要下载 `tunnel-client-runtime` 或 `runtime-cloudflared` 变体，因为本项目启动脚本需要完整客户端的 `doctor` 命令。

3. 解压后把 `tunnel-client.exe` 放到：

```text
tools/tunnel-client/tunnel-client.exe
```

4. 复制 Windows 示例 Profile，并只替换里面的 Windows Tunnel ID：

```powershell
cd 02_Development
py -3 setup.py
Copy-Item .\tunnel-profiles\chengxu-windows.example.yaml .\tunnel-profiles\chengxu-windows.yaml
notepad .\tunnel-profiles\chengxu-windows.yaml
```

保留 `api_key: env:CONTROL_PLANE_API_KEY` 和 `Authorization: env:CHENGXU_MCP_AUTHORIZATION`，不要把任何密钥写进 YAML。

5. 如果当前 PowerShell 已在 `02_Development` 目录，运行 `.\Start-Chengxu-OneClick.cmd`；也可以直接双击仓库中的 `02_Development/Start-Chengxu-OneClick.cmd`。首次启动时，服务管理器会在可见窗口中安全提示输入 Runtime API Key，并使用 Windows DPAPI 保存；随后启动 Relay、Agent、Tunnel 和 Web Console。

6. 确认 `http://127.0.0.1:8088/readyz` 返回成功，再到 ChatGPT 创建 Chengxu Windows 插件。

Web Console：`http://127.0.0.1:8090/`

### macOS 快速入口

前置条件：macOS、Python 3.10+、Homebrew、Xcode Command Line Tools（提供 `swiftc`），以及 OpenAI Platform 创建的 Mac Tunnel ID 和 Restricted Runtime API Key。

1. 下载本仓库：

```zsh
git clone https://github.com/D-Lobster/chengxu-desktop-agent-open.git
cd chengxu-desktop-agent-open
```

2. 安装 OpenAI 官方客户端：

```zsh
brew install openai/tools/tunnel-client
tunnel-client --version
```

3. 安装 Chengxu Mac Agent：

```zsh
zsh scripts/macos/install-agent.sh
```

4. 按安装器提示输入：
   - Mac 专属 Tunnel ID；
   - Workspace 路径（默认 `~/Developer`）；
   - Runtime API Key（隐藏输入）。

安装器会检查 Tunnel 权限和 MCP 配置，将密钥保存到当前用户 Keychain，创建 LaunchAgent 并启动服务。

5. 确认 `http://127.0.0.1:18088/readyz` 返回成功，再到 ChatGPT 创建 Chengxu Mac 插件。

**注意：**Windows 和 macOS 都必须先在 OpenAI Platform 创建各自的 Tunnel。Mac 安装器不会替你创建 Platform Tunnel，也不会自动选择 ChatGPT Workspace。

## OpenAI / ChatGPT 使用条件

- OpenAI Platform 的 Tunnel 属于 Organization 级资源；创建者需要 Tunnels Read + Manage。
- 长期运行 Tunnel Client 的 Runtime API Key 主体需要 Tunnels Read + Use。
- 在 ChatGPT 创建连接的操作者也需要 Tunnels Read + Use，并且 ChatGPT Workspace 必须允许创建自定义 MCP 连接。
- 当前 ChatGPT Web 完整自定义 MCP（含写入工具）适用于 Business、Enterprise 和 Edu；Pro 可连接自定义 MCP，但仅支持 read/fetch；Plus 当前不支持完整自定义 MCP 连接。具体以 OpenAI 最新帮助文档和工作区策略为准。
- 当前 Plugins 创建流程不需要先打开 Developer Mode。

## MCP 工具

**设备管理**
- `list_devices`
- `device_status`

**文件操作**
- `list_directory`
- `read_file`
- `create_directory`
- `write_file`
- `search_files`

**命令与后台任务**
- `run_command`
- `run_task`
- `start_background_task`
- `list_tasks`
- `get_task_status`
- `read_task_logs`
- `stop_task`

**项目与研发证据**
- `list_projects`
- `register_project`
- `get_project`
- `update_project`
- `archive_project`
- `inspect_project`
- `record_evidence`
- `list_evidence`

Windows Relay 和 macOS STDIO MCP 使用相同的工具契约。写文件、执行命令和后台任务仍受本机授权与 Workspace 范围约束。

## 安全边界

- 本机 MCP 不需要开放公网入站端口；Tunnel Client 主动访问 OpenAI HTTPS 服务。
- Windows Relay 只监听 `127.0.0.1`；Mac 使用 STDIO，不创建 HTTP MCP 监听端口。
- OpenAI Runtime API Key 只保存在 Windows DPAPI 或 macOS Keychain。
- Windows `DC_CLIENT_TOKEN` 是本机 Relay 凭据，不是 OpenAI Runtime API Key。
- `local-secrets/`、真实 Tunnel Profile、DPAPI 文件、Keychain 导出、日志、数据库、Workspace 和第三方二进制不得提交到 Git。
- Workspace 是文件工具访问范围，不是操作系统级沙箱；Shell 命令仍应遵循本机授权流程。

## 测试

在仓库根目录运行：

```bash
python -m compileall -q 02_Development
python -m unittest discover -s 02_Development -p "test_*.py" -v
```

macOS 原生资源检查：

```zsh
for script in scripts/macos/*.sh; do zsh -n "$script"; done
osacompile -o /tmp/approval_dialog.scpt 02_Development/approval_dialog.applescript
swiftc -typecheck scripts/macos/keychain-helper.swift
```

## 官方资料

- [OpenAI Secure MCP Tunnel](https://developers.openai.com/api/docs/guides/secure-mcp-tunnels)
- [OpenAI tunnel-client](https://github.com/openai/tunnel-client)
- [OpenAI Tunnel Permissions](https://github.com/openai/tunnel-client/blob/master/docs/permissions.md)
- [ChatGPT：连接自定义 MCP 服务器](https://help.openai.com/en/articles/12584461-connecting-custom-mcp-servers-in-chatgpt)

## License

Apache License 2.0，详见 [LICENSE](LICENSE)。