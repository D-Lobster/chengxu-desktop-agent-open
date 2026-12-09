# OpenAI Secure MCP Tunnel 接入指南

本文说明如何把 Chengxu Desktop Agent 的 Windows 与 macOS 两个本机版本注册到 OpenAI Platform，并连接到 ChatGPT Web。

## 1. 连接结构

Chengxu 使用 OpenAI 官方的 Secure MCP Tunnel 客户端。Tunnel Client 在本机主动建立出站 HTTPS 连接，OpenAI 将 ChatGPT 的 MCP 请求转发给本机 MCP 服务；本机不需要开放公网入站端口。

~~~text
ChatGPT Web
   |                       |
Chengxu Windows         Chengxu Mac
   |                       |
OpenAI Tunnel ID A      OpenAI Tunnel ID B
   |                       |
tunnel-client           tunnel-client
   |                       |
HTTP MCP Relay          local STDIO MCP
127.0.0.1:8765          stdio_server.py
   |                       |
Windows Agent           macOS Agent
~~~

**Windows 与 Mac 必须使用不同的 Tunnel ID。** Windows 使用 HTTP MCP URL，Mac 使用 STDIO 子进程绑定；两台机器也建议使用各自独立的 Runtime API Key，便于单独撤销和轮换。

## 2. 先区分三种 ID / Key

| 名称 | 从哪里取得 | 用途 |
|---|---|---|
| Tunnel ID | OpenAI Platform → Tunnels | 标识一个 Tunnel 对象，Windows 和 Mac 各一个 |
| Runtime API Key | OpenAI Platform → Runtime API Keys | 本机 tunnel-client 连接 OpenAI Tunnel，存入 DPAPI / Keychain |
| Admin API Key | OpenAI Platform → Admin API Keys | 仅在 CLI 创建、列出、修改或删除 Tunnel 时使用 |

Windows 还有一项本地凭据：

- **DC_CLIENT_TOKEN**：用于 Windows Tunnel Client 向本机 Relay 的 Bearer 认证。
- 它不是 OpenAI Runtime API Key。
- Windows 启动脚本从 local-secrets/client.cmd 读取它，并通过环境变量注入 MCP Authorization Header。
- Mac 使用 STDIO MCP，不需要 Windows Relay 的这个 HTTP Bearer Token。

不要把 Runtime API Key、Admin API Key 或 DC_CLIENT_TOKEN 粘贴到 ChatGPT 对话、GitHub Issue 或公开配置文件。

## 3. 在 OpenAI Platform 创建 Tunnel

使用具有组织管理权限的 OpenAI Platform 账号：

1. 打开 [Tunnels 管理页面](https://platform.openai.com/settings/organization/tunnels)。
2. 选择目标 Organization。
3. 创建第一个 Tunnel，建议命名为 **Chengxu Windows**。
4. 将 Tunnel 关联到准备使用的 ChatGPT Workspace。
5. 再创建第二个 Tunnel，建议命名为 **Chengxu Mac**，同样关联到目标 ChatGPT Workspace。
6. 分别保存两个 Tunnel ID。格式为 tunnel_ 加 32 位小写十六进制字符。
7. 创建完成后等待约 25–30 秒，再进行运行时连接和 ChatGPT 插件发现。

权限要求：

- 创建、修改或删除 Tunnel 的管理员：Tunnels Read + Manage。
- 如果管理员本人也要运行 Tunnel Client 或在 ChatGPT 中选择 Tunnel，还需要 Tunnels Use。
- 负责运行本机 Tunnel Client 的 Runtime Key 主体：Tunnels Read + Use。
- ChatGPT Connector 操作者也需要有权读取并使用目标 Tunnel。

如果只通过 Platform 网页创建 Tunnel，不需要为本机长期运行进程创建 Admin API Key。

官方权限说明：[Tunnel Permissions, Roles, and Groups](https://github.com/openai/tunnel-client/blob/master/docs/permissions.md)。

## 4. 创建 Runtime API Key

打开 [Runtime API Keys](https://platform.openai.com/settings/organization/api-keys)：

1. 创建一个新的 Restricted API Key。
2. 仅勾选 Tunnels Read 和 Tunnels Use。
3. 不要给长期运行的 Tunnel Client 使用 All 权限。
4. Windows 和 Mac 分别创建 Runtime API Key，避免两台机器共用同一凭据。
5. 复制密钥时只在本机安装器的隐藏输入框中输入，不要粘贴到 ChatGPT。

OPENAI_ADMIN_KEY 与 Runtime API Key 不可混用。Admin Key 只用于 tunnel-client admin tunnels create/list/update/delete 等管理操作；它不应放入长期运行的 Tunnel Client 配置。

## 5. Windows 版本安装与注册

### 5.1 安装官方 Tunnel Client

从 [OpenAI tunnel-client Releases](https://github.com/openai/tunnel-client/releases/latest) 下载 Windows 对应的官方版本。

本项目 Windows 配置曾使用并验证 v0.0.22。下载后将 tunnel-client.exe 放在：

~~~text
chengxu-desktop-agent/
└── tools/
    └── tunnel-client/
        └── tunnel-client.exe
~~~

该目录已被 .gitignore 排除，第三方二进制不会进入本仓库。

### 5.2 创建本机 Profile

在仓库中找到：

~~~text
02_Development/tunnel-profiles/chengxu-windows.example.yaml
~~~

复制为：

~~~text
02_Development/tunnel-profiles/chengxu-windows.yaml
~~~

编辑真实 Profile，只替换 control_plane.tunnel_id 为你自己的 Windows Tunnel ID。不要把 Runtime API Key 写入 YAML；示例使用 env:CONTROL_PLANE_API_KEY 引用运行时环境变量。

Profile 中的 MCP URL 固定为本机 Relay：

~~~yaml
mcp:
  server_urls:
    - channel: main
      url: "http://127.0.0.1:8765/mcp"
  extra_headers:
    Authorization: "env:CHENGXU_MCP_AUTHORIZATION"
~~~

Windows Tunnel 启动脚本会从本机 local-secrets/client.cmd 读取 DC_CLIENT_TOKEN，生成 CHENGXU_MCP_AUTHORIZATION 环境变量。不要删除这项 Authorization Header，也不要将它替换成 OpenAI Runtime API Key。

### 5.3 启动 Windows 服务

在 02_Development 目录运行：

~~~powershell
py -3 setup.py
~~~

然后从仓库根目录双击：

~~~text
02_Development/Start-Chengxu-OneClick.cmd
~~~

服务管理器会启动本机 Relay、Agent、Tunnel Client 和 Web Console。

首次启动 Tunnel Client 时，输入 OpenAI Runtime API Key。PowerShell 启动脚本通过 Windows DPAPI CurrentUser 加密保存密钥；后续启动从本机 DPAPI 文件读取，不需要将明文密钥保存在 Profile 中。

本机检查：

~~~powershell
Invoke-RestMethod http://127.0.0.1:8765/healthz
Invoke-RestMethod http://127.0.0.1:8088/healthz
Invoke-RestMethod http://127.0.0.1:8088/readyz
~~~

说明：

- 8765/healthz：检查本机 MCP Relay。
- 8088/healthz：检查 Tunnel Client 进程健康状态。
- 8088/readyz：检查 Tunnel Client 是否已达到可服务状态。仅仅进程存在不代表 Tunnel 已就绪。

## 6. macOS 版本安装与注册

### 6.1 安装 OpenAI Tunnel Client

macOS 使用 OpenAI 官方 Homebrew Formula：

~~~zsh
brew tap openai/tools
brew install openai/tools/tunnel-client
tunnel-client --version
~~~

### 6.2 安装 Chengxu Mac Agent

在仓库根目录执行：

~~~zsh
zsh scripts/macos/install-agent.sh
~~~

安装器会要求输入：

- Mac 专属 Tunnel ID。
- 本机授权 Workspace，默认 ~/Developer。
- Runtime API Key（隐藏输入）。

安装器会：

- 将 Runtime API Key 存入当前 macOS 用户的 Keychain。
- 生成本机 Tunnel Profile，并使用环境引用读取密钥。
- 运行 tunnel-client doctor 检查 Tunnel ID、Runtime Key 和 STDIO MCP 配置。
- 创建当前用户的 LaunchAgent。
- 启动 Tunnel Client，并检查 127.0.0.1:18088/readyz。

验证：

~~~zsh
launchctl print "gui/$(id -u)/com.dlobster.chengxu.tunnel-client"
curl -fsS http://127.0.0.1:18088/readyz
tail -f "$HOME/Library/Logs/Chengxu/tunnel-client.stderr.log"
~~~

Mac 使用本地 STDIO MCP，不开放 HTTP MCP 端口，也不加入 Windows Relay 的设备列表。

## 7. 在 ChatGPT Web 添加两个自定义 MCP 连接

前提：两个 Tunnel Client 均已运行并达到 Ready 状态，且 Tunnel 已关联到当前 ChatGPT Workspace。

1. 打开 ChatGPT Web，进入 **Plugins**。
2. 点击加号，选择 **Add custom MCP server**。
3. 名称填写 **Chengxu Windows**。
4. 在 Connection 中选择 **Tunnel**。
5. 选择或输入 Windows Tunnel ID。
6. 按当前 MCP 服务配置设置认证。不要把 OpenAI Runtime API Key 或 Windows DC_CLIENT_TOKEN 填入 ChatGPT 的认证字段；这些凭据由本机 Tunnel Client 安全管理。
7. 阅读风险提示并确认，选择 **Create as a plugin**。
8. 检查发现的工具和元数据。
9. 使用同样流程创建 **Chengxu Mac**，但选择 Mac Tunnel ID。
10. 开启新对话，在输入框输入 @，选择对应插件，调用 list_devices 和 device_status 验证。

ChatGPT 可能会根据工具权限和操作风险，对写入或修改动作要求额外确认。发布或启用工具前应检查工具清单和权限范围。

官方连接步骤：[Connecting custom MCP servers in ChatGPT](https://help.openai.com/en/articles/12584461-connecting-custom-mcp-servers-in-chatgpt)。

## 8. ChatGPT 套餐与权限限制

截至 2026-12-09，OpenAI Help Center 对 ChatGPT Web 自定义 MCP 的说明为：

| ChatGPT 套餐 | 自定义 MCP 能力 |
|---|---|
| Business | 完整 MCP，包括写入/修改工具 |
| Enterprise / Edu | 完整 MCP，包括写入/修改工具；支持工作区管理与 RBAC |
| Pro | 可连接自定义 MCP，但仅 read/fetch |
| Plus | 当前文档未列入完整自定义 MCP 支持范围 |

Business 工作区中，只有管理员和所有者可以创建并发布自定义 MCP 插件。Enterprise/Edu 可由管理员通过 RBAC 授权指定成员创建和测试，但只有管理员/所有者可发布。

这项限制只针对 ChatGPT Web 自定义 MCP 连接。ChatGPT Desktop 在受支持的桌面宿主中配置本机 STDIO MCP，是不同的连接方式；它要求桌面客户端运行在被控制的那台电脑上，不能让另一台电脑上的浏览器直接启动本机子进程。

**不要将“OpenAI Platform Tunnel 创建成功”误认为“ChatGPT Web 一定有权使用完整写入工具”。** Tunnel 资源权限和 ChatGPT 套餐/工作区权限是两个独立检查点。

## 9. 常见故障排查

### Tunnel 在 Platform 中存在，但 ChatGPT 看不到

依次检查：

1. Tunnel 创建时是否关联了正确的 ChatGPT Workspace。
2. 当前 ChatGPT 用户是否有 Tunnels Read + Use。
3. Tunnel 是否创建超过 25–30 秒。
4. 本机 Tunnel Client 是否运行。
5. /readyz 是否返回成功，而不只是进程存在。

### Runtime Key 返回 403

- tunnel-client 运行时需要 Tunnels Read + Use。
- 创建或修改 Tunnel 需要 Tunnels Read + Manage。
- 不要把 Admin Key 当成 Runtime Key。
- 检查 Runtime Key 所属主体是否被授予目标 Tunnel 的 Use 权限。

### Windows Tunnel 无法访问本机 Relay

检查：

- 127.0.0.1:8765/healthz 是否成功。
- Profile 中 MCP URL 是否为 http://127.0.0.1:8765/mcp。
- mcp.extra_headers.Authorization 是否引用 env:CHENGXU_MCP_AUTHORIZATION。
- local-secrets/client.cmd 是否存在。
- tunnel-client 日志是否有 401/403。

### macOS Tunnel 不 Ready

检查：

- LaunchAgent 是否启动。
- Keychain 中对应 Tunnel ID 的 Runtime API Key 是否有效。
- tunnel-client doctor --profile-file ... --explain 是否通过。
- 127.0.0.1:18088/readyz 与 ~/Library/Logs/Chengxu/ 日志。

## 10. 安全边界

- 本项目不要求开放公网入站端口。
- Windows Relay 只监听 127.0.0.1:8765。
- Mac 使用 STDIO，不创建 HTTP MCP 监听端口。
- Runtime API Key 仅保存在 Windows DPAPI 或 macOS Keychain。
- Tunnel Profile 只引用环境变量，不保存明文密钥。
- Windows 本地 Bearer Token 与 OpenAI Runtime API Key 必须分开管理。
- Workspace 限制文件工具访问范围，但不是操作系统级沙箱；Shell 命令仍应保留本机授权。
- 不要把 local-secrets/、真实 Tunnel Profile、日志、数据库、客户工程或第三方 Tunnel Client 二进制提交到 Git。
