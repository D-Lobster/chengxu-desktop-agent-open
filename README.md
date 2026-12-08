# 承序 · 本机执行器

**Chengxu Desktop Agent** 是一套面向本地研发工作的跨平台 Agent + MCP 工具体系。它让支持 MCP 的客户端通过受控本机执行器访问工程文件、执行开发任务、管理后台进程，并维护项目与研发证据。

## 平台状态

- Windows：本机 Relay / Agent、HTTP MCP、后台任务、项目登记和研发证据已完成实机验证
- macOS：原生授权弹窗、Keychain 凭据存储、STDIO MCP 和跨平台测试已完成基础验证
- macOS 实机：Intel x86_64、macOS 15.8.3、Python 3.14.5
- Python 核心仅使用标准库；无需安装第三方 Python 包
- OpenAI Secure MCP Tunnel 使用官方独立客户端，不随本仓库分发

## 架构

Windows 和 Mac 分别运行本机 MCP 入口，通过 OpenAI Secure MCP Tunnel 连接 ChatGPT。两台电脑不需要互相访问，也不需要开放公网入站端口。

```text
                   ChatGPT
                  /        \
       Chengxu Windows     Chengxu Mac
               |               |
       OpenAI Secure       OpenAI Secure
        MCP Tunnel          MCP Tunnel
               |               |
        tunnel-client     tunnel-client
               |               |
        HTTP MCP Relay      local STDIO MCP
               |               |
        Windows Agent       macOS Agent
          device-a          macos-local
```

**连接边界：**

- Windows 保留现有 Relay：`127.0.0.1:8765/mcp`，由 Windows tunnel-client 转发
- Mac 使用本地 `stdio_server.py`，由 Mac tunnel-client 作为 STDIO 子进程启动
- 两台设备各自使用独立的 OpenAI Secure MCP Tunnel ID 和 ChatGPT 自定义 MCP 连接
- Mac 不加入 Windows Relay 的 `device-b` 设备列表；Mac 的本机身份为 `macos-local`
- 不依赖 Tailscale，不开放 Relay 的 LAN / 公网监听，不需要 Windows 与 Mac 处于同一局域网

分开使用 Tunnel ID 是有意的隔离设计：Mac 使用 STDIO binding；OpenAI tunnel-client 不支持多个活动实例在同一 Tunnel ID 上并发承载 STDIO binding，因此不能与 Windows 的活动 tunnel-client 共用该 ID。

## MCP 工具

**设备管理**
- list_devices
- device_status

**文件操作**
- list_directory
- read_file
- create_directory
- write_file
- search_files

**命令与后台任务**
- run_command
- run_task
- start_background_task
- list_tasks
- get_task_status
- read_task_logs
- stop_task

**项目与研发证据**
- list_projects
- register_project
- get_project
- update_project
- archive_project
- inspect_project
- record_evidence
- list_evidence

Windows Relay 和本机 STDIO MCP 使用相同的工具实现与工具契约。

## Windows 快速启动

需要 Python 3.10+ 和 Python Launcher；当前实机验证环境为 Windows 11。

1. 进入 `02_Development`。
2. 初始化本机演示凭据：

```cmd
py -3 setup.py
```

3. 启动本机 Relay 和 Agent：

```cmd
Start-Chengxu.cmd
```

4. 如果需要完整服务管理、Web Console 和 ChatGPT Tunnel，使用：

```cmd
Start-Chengxu-OneClick.cmd
```

Windows Workspace 由 `DC_WORKSPACE` 环境变量指定；默认值可在 `Chengxu-Manager.ps1` 中调整。

后台任务日志默认按操作系统区域编码解码。如果某个子进程明确输出 UTF-8，可在启动 Agent 前设置 `DC_TASK_OUTPUT_ENCODING=utf-8`；默认不设置时继续使用系统区域编码。

### Windows Secure MCP Tunnel（ChatGPT Web / HTTP）

Windows 当前使用 OpenAI 官方 Secure MCP Tunnel 客户端：

- 官方仓库：https://github.com/openai/tunnel-client
- 当前已验证版本：`0.0.22`
- 本机 MCP：`http://127.0.0.1:8765/mcp`
- Tunnel profile：`02_Development/tunnel-profiles/chengxu-windows.yaml`
- 启动入口：`Start-Chengxu-Tunnel.ps1`，由 `Chengxu-Manager.ps1` 管理

Runtime API Key 使用 Windows DPAPI 保护；不要把密钥、Tunnel profile 或 `local-secrets` 提交到 Git。

## macOS 本机 MCP 部署

Mac 使用独立 Secure MCP Tunnel 和本机 STDIO MCP。无需安装 Tailscale，也无需让 Mac 连接 Windows 的 Relay。

### 1. 安装 OpenAI tunnel-client

```zsh
brew tap openai/tools
brew install openai/tools/tunnel-client
tunnel-client --version
```

官方仓库：https://github.com/openai/tunnel-client

### 2. 准备 Mac Tunnel

在 OpenAI Platform 的 Tunnels 管理页面为 Mac 创建一个独立 Tunnel ID（创建需要 **Tunnels Read + Manage**），并将它关联到当前 Platform 组织和目标 ChatGPT Workspace。另准备具有 **Tunnels Read + Use** 权限的 Runtime API Key。

- Tunnels 管理：https://platform.openai.com/settings/organization/tunnels
- Runtime API Keys：https://platform.openai.com/settings/organization/api-keys

不要复用 Windows 正在运行的 Tunnel ID。不要把 Runtime API Key 粘贴到聊天窗口或写入 profile。

### 3. 安装 Mac 本机 Agent

在仓库根目录执行：

```zsh
zsh scripts/macos/install-agent.sh
```

安装器会隐藏输入 Runtime API Key，并将其保存到当前用户的 macOS Keychain。Tunnel ID、Workspace 和非敏感配置保存在：

```text
~/Library/Application Support/Chengxu/
```

安装器会先执行 `tunnel-client doctor --profile-file ... --explain`，通过后创建当前用户的 LaunchAgent。Agent 在用户登录后启动，退出后由 launchd 自动重启。

默认 Workspace：`~/Developer`。

### 4. 验证 Mac

```zsh
launchctl print "gui/$(id -u)/com.dlobster.chengxu.tunnel-client"
curl -fsS http://127.0.0.1:18088/readyz
tail -f "$HOME/Library/Logs/Chengxu/tunnel-client.stderr.log"
```

### 5. 在 ChatGPT 添加 Mac MCP

在 ChatGPT Plugins 中新增一个自定义 MCP Server：

1. 选择 **Add custom MCP server**。
2. Connection 选择 **Tunnel**。
3. 选择或粘贴 Mac 专属 Tunnel ID。
4. 名称填写 **Chengxu Mac**。
5. 创建插件并刷新工具列表。

Windows 原有的 Chengxu MCP 连接保持不变。Mac 的 `list_devices` 返回 `macos-local`。

卸载 Mac LaunchAgent：

```zsh
zsh scripts/macos/uninstall-agent.sh
```

### 本地 STDIO MCP 手动运行

如需不经过 Tunnel，直接在本机 MCP 宿主中测试：

```zsh
python3 02_Development/stdio_server.py --root "$HOME/Developer"
```

macOS STDIO 模式使用系统原生三选一授权弹窗。拒绝、超时或无 GUI 均按拒绝处理。

## 测试

在仓库根目录运行：

```bash
python -m compileall -q 02_Development
python -m unittest discover -s 02_Development -p "test_*.py" -v
```

macOS 原生资源检查：

```zsh
for script in scripts/macos/*.sh; do zsh -n "$script"; done
osacompile -o /tmp/approval-dialog.scpt 02_Development/approval_dialog.applescript
swiftc -typecheck scripts/macos/keychain-helper.swift
```

## 安全边界

- OpenAI Secure MCP Tunnel 使用客户端主动发起的出站 HTTPS；本项目不开放公网入站 MCP 端口。
- Windows Relay 默认只监听 `127.0.0.1`。
- Mac 使用本地 STDIO，不创建 HTTP MCP 监听端口。
- Windows 本机凭据使用 DPAPI；macOS Runtime API Key 使用 Keychain。
- LaunchAgent 运行在当前登录用户会话中，以支持 macOS 原生授权界面；不要将其改为系统 LaunchDaemon。
- 文件工具限制在启动 Agent 时指定的 Workspace。Workspace 是文件访问边界，不是操作系统级沙箱。
- Shell 命令和后台任务创建需要本机授权；macOS 授权默认拒绝、超时拒绝、无 GUI 时拒绝。
- 会话授权只在当前 Agent 进程内有效，进程退出后自动清除。
- `local-secrets`、`tunnel-profiles`、Runtime API Key、Agent Token、DPAPI 文件、日志、数据库、Workspace 和第三方二进制均不得提交到仓库。

## License

Apache License 2.0，详见 [LICENSE](LICENSE)。
