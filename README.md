# 承序 · 本机执行器

**Chengxu Desktop Agent** 是一套面向本地研发工作的跨平台 Agent + MCP 工具体系。它让支持 MCP 的客户端通过受控 Agent 访问本机工程文件、执行开发任务、管理后台进程，并维护项目与研发证据。

## 平台状态

- Windows：已完成本地 Relay / Agent、后台任务、文件工具和 MCP HTTP / STDIO 验证
- macOS：已完成原生授权弹窗、Keychain 凭据存储、LaunchAgent 安装脚本和跨平台测试
- macOS 实机验证环境：Intel Mac、macOS 15.8.3、Python 3.14.5
- Python 仅使用标准库；无需安装第三方 Python 包

## 架构

~~~text
MCP Client (ChatGPT / Codex / other MCP hosts)
             |
       MCP HTTP / STDIO
             |
         MCP Relay
     Windows host, loopback
             |
       Device routing
          /       \
 Windows Agent   macOS Agent
   device-a        device-b
          \       /
        Authorized Workspace
~~~

典型部署方式：

- Windows 主机运行 Relay，默认只监听 127.0.0.1:8765
- Windows Agent 直接连接本机 Relay
- macOS Agent 通过 Tailscale Serve 提供的 tailnet HTTPS 地址连接 Windows Relay
- MCP 客户端仍使用现有 Relay 入口，不需要为每台设备重新开发一套 MCP 服务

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

## Windows 快速启动

需要 Python 3.10+ 和 Python Launcher；当前实机验证环境为 Windows 11。

1. 进入 02_Development。
2. 初始化本机演示凭据：

~~~cmd
py -3 setup.py
~~~

3. 启动本机 Relay 和 Agent：

~~~cmd
Start-Chengxu.cmd
~~~

4. 如果需要完整服务管理、Web Console 和 ChatGPT Tunnel，按下文配置 Tunnel Client 后运行：

~~~cmd
Start-Chengxu-OneClick.cmd
~~~

默认 Workspace 为当前用户的 Developer 目录。可以通过 DC_WORKSPACE 环境变量指定其他目录。

后台任务日志默认按操作系统区域编码解码。如果某个子进程明确输出 UTF-8，可在启动 Agent 前设置 DC_TASK_OUTPUT_ENCODING=utf-8；默认不设置时继续使用系统区域编码。

### ChatGPT Web / HTTP Tunnel

本项目不捆绑第三方 Tunnel Client 二进制。请从 OpenAI 官方仓库获取对应 Windows 发行包：

https://github.com/openai/tunnel-client

将官方 Windows 客户端放到：

~~~text
tools/tunnel-client/tunnel-client.exe
~~~

随后在 02_Development/tunnel-profiles/ 中创建自己的 Tunnel profile，默认 profile 名称为 chengxu-windows。不要把真实 Tunnel ID、Runtime API Key、Client Token 或 profile 文件提交到 Git。

如果网络需要本机代理，可通过 CHENGXU_HTTPS_PROXY 环境变量配置；启动脚本不会写入个人代理地址。

## macOS Agent 部署

macOS Agent 作为第二台设备连接现有 Windows Relay，不需要在 Mac 上再运行一套 Relay。

### 1. 准备 Tailscale

在 Windows 和 Mac 安装 Tailscale，并登录同一个 tailnet。

### 2. Windows 主机发布私有 Relay 入口

确保 Windows Relay 已在本机 127.0.0.1:8765 正常运行，然后在 Windows 管理员终端执行：

~~~powershell
tailscale serve --bg 8765
tailscale serve status
~~~

也可以在 Windows 管理员 PowerShell 中运行仓库内的辅助脚本：

~~~powershell
.\scripts\windows\enable-tailscale-serve.ps1
~~~

记录 Tailscale Serve 显示的 HTTPS 地址，例如：

~~~text
https://windows-host.example-tailnet.ts.net
~~~

Tailscale Serve 只向同一 tailnet 提供服务。不要使用 Tailscale Funnel，也不要把 Relay 端口直接开放到公网。

参考：[Tailscale Serve 文档](https://tailscale.com/docs/reference/tailscale-cli/serve)。

### 3. 在 Mac 安装 Agent

在仓库根目录执行：

~~~zsh
zsh scripts/macos/install-agent.sh
~~~

安装器会询问：

- Device ID：默认 device-b（仅在该 ID 未分配给其他电脑时使用）
- Windows Relay 的 Tailscale HTTPS 地址
- 授权 Workspace：默认 ~/Developer
- 对应设备的 Agent Token

首次演示凭据由 02_Development/setup.py 生成。device-b 对应的本机令牌保存在 Windows 的 local-secrets/agent-b.cmd 中。不要把该文件提交到 Git，也不要把 Token 发到聊天窗口；请在 Mac 安装器的隐藏输入提示中本地输入。

安装器会把 Token 写入 macOS Keychain，并创建当前用户的 LaunchAgent。Agent 在用户登录后启动，退出后由 launchd 自动重启。

状态检查：

~~~zsh
launchctl print "gui/$(id -u)/com.dlobster.chengxu.agent.device-b"
tail -f "$HOME/Library/Logs/Chengxu/agent-device-b.log"
~~~

卸载 LaunchAgent：

~~~zsh
zsh scripts/macos/uninstall-agent.sh
~~~

然后通过现有 Chengxu MCP 连接调用 list_devices，确认 device-b 在线，再用 list_directory 验证授权 Workspace。

## 本地 STDIO MCP

对于支持本地 STDIO MCP 的宿主，可以直接运行：

~~~zsh
python3 02_Development/stdio_server.py --root "$HOME/Developer"
~~~

macOS STDIO 模式使用系统原生授权弹窗。Windows 使用对应的本机授权界面。

## 测试

在仓库根目录运行：

~~~bash
python 02_Development/setup.py
python -m compileall -q 02_Development
python -m unittest discover -s 02_Development -p "test_*.py" -v
~~~

macOS 原生资源检查：

~~~zsh
for script in scripts/macos/*.sh; do zsh -n "$script"; done
osacompile -o /tmp/approval-dialog.scpt 02_Development/approval_dialog.applescript
swiftc -typecheck scripts/macos/keychain-helper.swift
~~~

GitHub Actions 在 Windows、macOS 和 Ubuntu 上运行跨平台测试。

## 安全边界

- Relay 默认只监听本机回环地址；跨设备连接优先使用 Tailscale Serve 的 tailnet HTTPS 入口。
- 不要将 Relay 直接暴露到公网，不要使用 Funnel 代替 Serve。
- 文件工具限制在启动 Agent 时指定的 Workspace。
- Workspace 是文件工具边界，不是操作系统级沙箱；Shell 命令仍可能访问其他系统路径。
- 命令执行需要本机授权；macOS 授权默认拒绝、超时拒绝、无 GUI 时拒绝。
- Windows 本地凭据使用 DPAPI；macOS Agent Token 使用 Keychain。
- local-secrets、tunnel-profiles、workspace、logs、数据库、日志和第三方 Tunnel Client 二进制均不应提交到仓库。
- OpenAI Tunnel Client 与 Tailscale 是独立产品，本仓库不分发其二进制。

## License

Apache License 2.0，详见 LICENSE。
