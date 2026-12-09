# Chengxu Desktop Agent：从零连接 ChatGPT

> **目标：**从第一次下载仓库开始，完成 OpenAI Platform 注册、本机 Windows / macOS 安装、Secure MCP Tunnel 连接，以及 ChatGPT 自定义 MCP 插件创建。完成后，ChatGPT 可以调用你本机的 Chengxu 工具。
>
> 本手册以 2026-12-09 可查到的 OpenAI 官方文档和本仓库当前代码为准。OpenAI 页面名称或套餐政策可能更新；遇到 UI 差异时，以文末官方文档为准。

## 先理解整条链路

这不是把一个插件文件上传到 ChatGPT 就结束。需要完成三个环节：

1. **OpenAI Platform：**创建 Tunnel 和 Runtime API Key，授权谁能使用 Tunnel。
2. **本机电脑：**安装 Chengxu Agent 和 OpenAI 官方 tunnel-client，让本机 MCP 服务通过出站 HTTPS 接入 Tunnel。
3. **ChatGPT Web：**创建一个自定义 MCP 插件，连接到刚才创建的 Tunnel。

```text
                    OpenAI Platform
                  Tunnel ID + Runtime Key
                           |
                           |
ChatGPT Web                 |                  本机电脑
自定义 MCP 插件 ------------+---------- Secure MCP Tunnel
      |                                      |
      |                                      |
      +-- Chengxu Windows                    +-- tunnel-client
      |       |                              |
      |       +-- HTTP MCP Relay <------------+
      |               |
      |            Agent
      |               |
      |          Windows Workspace
      |
      +-- Chengxu Mac
              |
              +-- STDIO MCP <-----------------+
                      |
                    Agent
                      |
                 macOS Workspace
```

- `tunnel-client` 是 OpenAI 官方客户端，不是本仓库自己编写的程序。
- Chengxu 是本机 MCP 服务和研发执行器。
- ChatGPT 插件是 ChatGPT Web 中保存的连接入口。
- 本机 MCP 不需要开放公网入站端口；`tunnel-client` 主动通过 HTTPS 连接 OpenAI。

**开源与插件发布是两回事：**GitHub 上公开的是 Chengxu 源码。通过 Secure MCP Tunnel 创建的是你自己 ChatGPT Workspace 内的私有自定义 MCP 连接，不会自动发布到 GPT Store 或公共插件目录。每个使用者都要用自己的 OpenAI Platform 权限创建 Tunnel，再在自己的 ChatGPT Workspace 添加连接。
- **Windows 和 Mac 是两个独立部署。**如果两台电脑都要接入，创建两个 Tunnel ID、两把 Runtime API Key、两个 ChatGPT 插件。

如果只想连接 Windows，只做 Windows 章节即可；只连接 Mac，只做 Mac 章节即可。

---

## 0. 开始前先确认 OpenAI 账号条件

### 0.1 Platform 账号与 ChatGPT 账号不是同一个设置入口

需要分别访问：

- **OpenAI Platform：**管理 Organization、Tunnel、Runtime API Key。
- **ChatGPT Web：**创建和使用自定义 MCP 插件。

ChatGPT 订阅套餐不等于 Platform 的 Tunnel 权限。登录 Platform 后，先确认当前选中的 Organization 是你准备使用的组织。

### 0.2 ChatGPT Web 套餐限制

根据 OpenAI 当前自定义 MCP 帮助文档：

| ChatGPT 套餐 | Web 自定义 MCP 能力 |
|---|---|
| Business | 完整 MCP，支持读写工具 |
| Enterprise / Edu | 完整 MCP，支持读写工具；权限可通过 RBAC 管理 |
| Pro | 可连接自定义 MCP，但仅支持 read / fetch |
| Plus | 当前不支持完整自定义 MCP 连接 |

因此，如果你的目标是让 ChatGPT 直接修改本机文件、执行命令和管理后台任务，需要确认当前 ChatGPT Workspace 支持完整 MCP。仅有 Platform Tunnel 和 Runtime API Key，并不能绕过 ChatGPT 套餐限制。

Business 工作区通常由管理员或所有者创建、发布自定义 MCP 插件。Enterprise / Edu 可由管理员通过 RBAC 授权指定成员创建和测试，发布仍由管理员或所有者完成。

### 0.3 本手册使用当前 Plugins 流程

当前 OpenAI 帮助文档给出的流程是：

`Plugins` → `+` → `Add custom MCP server`

**不需要先打开 Developer Mode。**

自定义 MCP 连接目前通过 ChatGPT Web 创建，不支持直接在 ChatGPT 手机端创建。

---

## 1. 在 OpenAI Platform 创建 Tunnel

### 1.1 打开 Tunnel 管理页面

使用有权限的 OpenAI Platform 账号登录：

- [OpenAI Platform - Tunnels](https://platform.openai.com/settings/organization/tunnels)

确认页面左上角或组织选择器中，选中的是正确的 **Organization**。

### 1.2 创建 Windows Tunnel

在 Tunnels 管理页面创建一个 Tunnel：

- Name：`Chengxu Windows`
- Organization：选择当前需要使用的 Platform Organization
- ChatGPT Workspace：选择之后要创建自定义 MCP 插件的目标 ChatGPT Workspace
- Description：如果界面提供该字段，可填写用途说明（可选）

保存后，复制系统生成的 Tunnel ID。Tunnel ID 类似：

```text
tunnel_0123456789abcdef0123456789abcdef
```

这里的示例 ID 仅用于说明格式，不能直接用于真实部署。

### 1.3 创建 Mac Tunnel

如果还要接入 Mac，再创建第二个 Tunnel：

- Name：`Chengxu Mac`
- Organization：选择目标 Platform Organization
- ChatGPT Workspace：选择目标 ChatGPT Workspace
- Description：如果界面提供该字段，可填写用途说明（可选）

保存并复制 Mac Tunnel ID。

### 1.4 为什么不能共用 Tunnel ID？

Windows 的 tunnel-client 连接方式是 HTTP MCP Relay；Mac 的 tunnel-client 连接方式是 STDIO 子进程。

OpenAI tunnel-client 对 STDIO binding 有部署限制：同一个 Tunnel ID 不支持多个活动 tunnel-client 实例并发承载 STDIO binding。为避免两台机器相互抢占、路由混淆和故障排查困难，本项目规定：

| 电脑 | Tunnel 名称 | MCP 方式 | Tunnel ID |
|---|---|---|---|
| Windows | Chengxu Windows | HTTP | 独立 ID A |
| Mac | Chengxu Mac | STDIO | 独立 ID B |

每个 Tunnel ID 必须同时配置在对应本机 tunnel-client 和 ChatGPT 插件中。

### 1.5 特别注意 Organization 与 Workspace 关联

Tunnel 至少需要包含：

- 管理该 Tunnel 的 Platform Organization；
- 要在 ChatGPT 中创建插件的目标 ChatGPT Workspace。

**仅关联 Platform Organization，不代表 Tunnel 一定会出现在 ChatGPT Workspace 的 Tunnel 选择列表中。**

个人账号请使用属于该 ChatGPT 账号的个人 Platform Organization。企业账号如果无法自动建立 Platform Organization 与 ChatGPT Workspace 的关联，需要联系 OpenAI 账号团队处理企业映射。

创建完成后等待约 25–30 秒，再进行本机运行和 ChatGPT 插件发现。

---

## 2. 配置 Tunnel 权限

OpenAI Tunnel 权限与 ChatGPT Workspace 插件权限是两套独立权限，不能混为一谈。

### 2.1 谁需要什么权限？

| 使用者 | Platform Tunnel 权限 | 用途 |
|---|---|---|
| 创建或编辑 Tunnel 的管理员 | Tunnels Read + Manage | 创建、修改、删除 Tunnel |
| 本机 tunnel-client 的 Runtime Key 主体 | Tunnels Read + Use | 长期运行 Tunnel Client |
| 在 ChatGPT 中添加 Tunnel 插件的人 | Tunnels Read + Use | 选择和使用 Tunnel |
| 同时负责管理又要使用 Tunnel 的管理员 | Read + Manage + Use | 管理、运行和连接 |

权限名称在 OpenAI Platform 中显示为：

- Read：查看 Tunnel。
- Manage：创建、修改、删除 Tunnel。
- Use：运行 Tunnel Client，或在 ChatGPT Connector 中选择该 Tunnel。

这些是 Organization 级别权限。组织管理员可以在 Organization Roles / Groups 中分配。

### 2.2 ChatGPT Workspace 还需要单独授权

除了 Platform Tunnel 权限，还需要 ChatGPT Workspace 允许用户创建和使用自定义 MCP 连接。

Business：通常只有管理员和所有者可以创建、发布。

Enterprise / Edu：管理员可通过 RBAC 授权成员创建和测试，发布由管理员或所有者完成。

如果 ChatGPT 中没有 `Add custom MCP server`，先检查套餐和 Workspace 管理策略，不要反复重装本机 Agent。

---

## 3. 创建 Runtime API Key

### 3.1 打开 Runtime API Keys 页面

访问：

[OpenAI Platform - Runtime API Keys](https://platform.openai.com/settings/organization/api-keys)

创建一把 Restricted API Key。

### 3.2 只授予需要的权限

在权限选择中只开启：

- Tunnels Read
- Tunnels Use

不要给长期运行的 tunnel-client 使用 All 权限。

建议创建两把独立 Runtime API Key：

- Windows Runtime API Key：供 Windows 使用。
- Mac Runtime API Key：供 Mac 使用。

这样一台设备的密钥需要轮换或撤销时，不会影响另一台设备。

### 3.3 这三个值一定要区分

| 名称 | 从哪里取得 | 用在哪里 |
|---|---|---|
| Tunnel ID | Platform → Tunnels | 本机 Tunnel Profile 和 ChatGPT 插件选择同一个 ID |
| Runtime API Key | Platform → Runtime API Keys | 本机 tunnel-client 连接 OpenAI |
| Admin API Key | Platform → Admin API Keys | 仅在 CLI 创建、列出、修改、删除 Tunnel 时使用 |

**通过 Platform 网页创建 Tunnel，不需要额外创建 Admin API Key。**

本项目长期运行只需要 Runtime API Key。不要把 Admin API Key 当作 Runtime API Key。

### 3.4 绝对不要把密钥发给 ChatGPT

Runtime API Key 只在本机安装器的隐藏输入框中输入。

- Windows：由 DPAPI CurrentUser 加密保存。
- macOS：由当前用户 Keychain 保存。

不要把 Runtime API Key、Admin API Key 或 Windows `DC_CLIENT_TOKEN` 粘贴到 ChatGPT 对话、GitHub Issue、README 或真实 YAML Profile。

---

## 4. Windows 安装与注册

本节对应 Chengxu Windows 版本。

### 4.1 Windows 环境要求

- Windows 10 / 11，64 位 Intel / AMD 电脑优先使用 amd64 客户端。
- Python 3.10 或更高版本。
- Python Launcher，命令为 `py -3`。
- Git。
- OpenAI Platform 创建的 Windows Tunnel ID。
- Restricted Runtime API Key，权限为 Tunnels Read + Use。

### 4.2 下载 Chengxu 源码

打开 PowerShell 或 CMD：

```powershell
git clone https://github.com/D-Lobster/chengxu-desktop-agent-open.git
cd chengxu-desktop-agent-open
```

如果已经下载 ZIP 并解压，则进入解压后的仓库根目录即可。

### 4.3 下载正确的 OpenAI tunnel-client

打开：

[OpenAI tunnel-client Releases](https://github.com/openai/tunnel-client/releases/latest)

截至 2026-12-09，最新公开 Release 为 `v0.0.22`。

Windows Intel / AMD 64 位设备选择完整客户端：

```text
tunnel-client-v0.0.22-windows-amd64.zip
```

Windows ARM64 设备选择：

```text
tunnel-client-v0.0.22-windows-arm64.zip
```

**一定要选完整客户端 tunnel-client，不要选 runtime 变体。**

以下两类不适用于本项目当前 Windows 启动脚本：

- `tunnel-client-runtime-...`
- `tunnel-client-runtime-cloudflared-...`

它们是精简运行时，不提供本项目启动脚本需要的完整 `doctor`、Profile 等管理能力。

下载 ZIP 后解压，在仓库根目录创建：

```text
tools/
└── tunnel-client/
    └── tunnel-client.exe
```

PowerShell 示例：

```powershell
New-Item -ItemType Directory -Force .\tools\tunnel-client | Out-Null
$client = Get-ChildItem "$env:USERPROFILE\Downloads" -Filter tunnel-client.exe -Recurse | Select-Object -First 1
if (-not $client) { throw "Extracted tunnel-client.exe was not found under Downloads." }
Copy-Item $client.FullName ".\tools\tunnel-client\tunnel-client.exe"
.\tools\tunnel-client\tunnel-client.exe --version
.\tools\tunnel-client\tunnel-client.exe help quickstart
```

如果解压目录中还包含 cloudflared、许可证或其他文件，本项目当前不要求将它们放进 Chengxu 仓库。只需要将完整客户端 `tunnel-client.exe` 放在指定路径。

第三方 OpenAI 客户端不随本仓库分发，`tools/tunnel-client/` 已加入 Git 忽略规则。

### 4.4 初始化本机凭据

进入 `02_Development`：

```powershell
cd 02_Development
py -3 setup.py
```

此命令会初始化本机演示用凭据：

- Relay 凭据；
- Agent A / Agent B 凭据；
- 本机 Client Token；
- 测试 Workspace 目录。

这些内容生成在 `02_Development/local-secrets/` 等本机目录中，不会提交到 Git。

**注意：本机 `DC_CLIENT_TOKEN` 与 OpenAI Runtime API Key 不是同一个东西。**

### 4.5 创建 Windows Tunnel Profile

复制仓库提供的示例：

```powershell
Copy-Item .\tunnel-profiles\chengxu-windows.example.yaml .\tunnel-profiles\chengxu-windows.yaml
notepad .\tunnel-profiles\chengxu-windows.yaml
```

只需要把示例 Tunnel ID：

```yaml
tunnel_id: "tunnel_0123456789abcdef0123456789abcdef"
```

替换为你在 OpenAI Platform 创建的 **Chengxu Windows Tunnel ID**。

以下字段必须保留：

```yaml
control_plane:
  base_url: "https://api.openai.com"
  tunnel_id: "替换为你的Windows Tunnel ID"
  api_key: "env:CONTROL_PLANE_API_KEY"

health:
  listen_addr: "127.0.0.1:8088"

mcp:
  server_urls:
    - channel: main
      url: "http://127.0.0.1:8765/mcp"
  extra_headers:
    Authorization: "env:CHENGXU_MCP_AUTHORIZATION"
```

字段说明：

- `control_plane.tunnel_id`：你的 Windows Tunnel ID。
- `api_key`：通过环境变量读取 OpenAI Runtime API Key。
- `127.0.0.1:8765/mcp`：Windows 本机 Relay 地址，不是公网地址。
- `CHENGXU_MCP_AUTHORIZATION`：由启动脚本从本机 `local-secrets/client.cmd` 读取 `DC_CLIENT_TOKEN` 后生成。

**不要将 Runtime API Key 或 DC_CLIENT_TOKEN 写进这个 YAML。**

真实 Profile 文件 `chengxu-windows.yaml` 已被 Git 忽略；只有 `.example.yaml` 示例会进入公共仓库。

### 4.6 启动 Windows 服务

在 `02_Development` 目录双击：

```text
Start-Chengxu-OneClick.cmd
```

首次启动时，服务管理器会在当前可见窗口中提示：

```text
OpenAI Runtime API Key
```

输入刚刚创建的 Restricted Runtime API Key。输入过程中不会回显明文。

服务管理器会使用 Windows DPAPI CurrentUser 加密保存密钥，文件位置为：

```text
02_Development/local-secrets/control-plane-api-key.dpapi
```

后续启动不需要重新输入。

服务管理器随后启动：

1. HTTP MCP Relay；
2. Windows Agent A；
3. OpenAI tunnel-client；
4. Chengxu Web Console。

保持服务管理器窗口运行。按 `Q` 会停止由管理器管理的本机服务。

### 4.7 验证 Windows Tunnel

打开另一个 PowerShell 窗口，检查：

```powershell
Invoke-RestMethod http://127.0.0.1:8765/healthz
Invoke-RestMethod http://127.0.0.1:8088/healthz
Invoke-RestMethod http://127.0.0.1:8088/readyz
```

三个地址分别代表：

| 地址 | 检查对象 |
|---|---|
| `8765/healthz` | Chengxu HTTP MCP Relay |
| `8088/healthz` | tunnel-client 进程健康 |
| `8088/readyz` | Tunnel 是否已达到可服务状态 |

**必须确认 `/readyz` 成功，再去 ChatGPT 创建插件。**

Web Console：

```text
http://127.0.0.1:8090/
```

### 4.8 Windows Runtime API Key 更换

如果 Runtime API Key 被撤销、权限变化或需要轮换：

1. 在服务管理器中按 `Q` 停止服务。
2. 双击 `02_Development/Reset-Chengxu-ApiKey.cmd` 删除本机 DPAPI 密钥文件。
3. 重新启动 `Start-Chengxu-OneClick.cmd`。
4. 输入新的 Runtime API Key。
5. 再次确认 `http://127.0.0.1:8088/readyz` 成功。

---

## 5. macOS 安装与注册

本节对应 Chengxu Mac 版本。

### 5.1 macOS 环境要求

- macOS，Intel 或 Apple Silicon 均可。
- Python 3.10 或更高版本。
- Homebrew。
- Xcode Command Line Tools，提供 Swift 编译器 `swiftc`。
- OpenAI Platform 创建的 Mac Tunnel ID。
- Restricted Runtime API Key，权限为 Tunnels Read + Use。

如果尚未安装 Xcode Command Line Tools：

```zsh
xcode-select --install
```

### 5.2 下载 Chengxu 源码

```zsh
git clone https://github.com/D-Lobster/chengxu-desktop-agent-open.git
cd chengxu-desktop-agent-open
```

### 5.3 安装 OpenAI 官方 tunnel-client

macOS 使用 OpenAI 官方 Homebrew 安装方式：

```zsh
brew install openai/tools/tunnel-client
tunnel-client --version
tunnel-client help quickstart
```

建议使用 Homebrew，不要直接下载 ZIP 后绕过 macOS Gatekeeper。

官方客户端仓库：

https://github.com/openai/tunnel-client

### 5.4 启动 Mac 安装器

在仓库根目录执行：

```zsh
zsh scripts/macos/install-agent.sh
```

安装器会依次询问：

**第一项：Mac Tunnel ID**

输入你在 OpenAI Platform 创建的 `Chengxu Mac` Tunnel ID。

不要输入 Windows Tunnel ID。

**第二项：Workspace**

默认值：

```text
~/Developer
```

也可以输入其他已经存在的本机目录。Agent 的文件工具将限制在该 Workspace 范围内。

**第三项：Runtime API Key**

输入 Mac 专属 Restricted Runtime API Key。

输入时不会回显明文。

如果 Keychain 中已经存在同一 Tunnel ID 的密钥，安装器会询问是否复用：

- 直接回车 / Y：复用已有密钥。
- 输入 N：重新输入新密钥并替换。

### 5.5 安装器自动完成哪些工作？

安装器会自动：

1. 编译本机 Keychain helper。
2. 将 Runtime API Key 保存到当前用户 macOS Keychain。
3. 生成本机 Tunnel Profile。
4. 生成非敏感 Agent 配置。
5. 验证 Runtime API Key 是否有权读取目标 Tunnel。
6. 执行 `tunnel-client doctor`。
7. 创建 `com.dlobster.chengxu.tunnel-client` LaunchAgent。
8. 启动 Tunnel Client。
9. 检查本机 Ready 状态。

配置目录：

```text
~/Library/Application Support/Chengxu/
```

日志目录：

```text
~/Library/Logs/Chengxu/
```

### 5.6 验证 Mac Tunnel

```zsh
launchctl print "gui/$(id -u)/com.dlobster.chengxu.tunnel-client"
curl -fsS http://127.0.0.1:18088/readyz
tail -f "$HOME/Library/Logs/Chengxu/tunnel-client.stderr.log"
```

`/readyz` 成功后，才继续在 ChatGPT 添加插件。

Mac 使用本地 STDIO MCP，不创建 HTTP MCP 监听端口，也不会出现在 Windows Relay 的设备列表中。Mac 本机设备标识为 `macos-local`。

LaunchAgent 运行在当前登录用户的 GUI 会话中；Mac 注销用户后服务不会继续工作。不要将它改成系统级 LaunchDaemon，否则可能影响本机授权弹窗。

### 5.7 卸载 Mac Agent

停止并移除 LaunchAgent：

```zsh
zsh scripts/macos/uninstall-agent.sh
```

此操作保留 Workspace、配置、日志和 Keychain 密钥。只有在确定不再使用该 Tunnel 时，才单独删除对应 Keychain 凭据。

---

## 6. 在 ChatGPT Web 创建自定义 MCP 插件

**只有在对应电脑的 `/readyz` 已经成功后，才执行本节。**

### 6.1 打开 ChatGPT Web

使用有权创建自定义 MCP 插件的 ChatGPT 账号，并确认当前处于目标 Workspace。

打开 ChatGPT Web。

### 6.2 创建 Windows 插件

进入：

```text
Plugins → + → Add custom MCP server
```

按界面填写：

| 字段 | 填写内容 |
|---|---|
| Name | `Chengxu Windows` |
| Description | `Control my local Windows development workstation`（可选） |
| Connection | `Tunnel` |
| Tunnel | 选择或粘贴 Windows Tunnel ID |

如果 Tunnel 出现在下拉列表中，直接选择 `Chengxu Windows` 对应的 Tunnel。

如果没有出现，可粘贴刚刚从 Platform 复制的 Windows Tunnel ID。

### 6.3 Authentication 怎么选？

本仓库当前不要求在 ChatGPT 插件中输入 Runtime API Key 或本机 `DC_CLIENT_TOKEN`：

- OpenAI Runtime API Key 只由本机 tunnel-client 使用。
- Windows 本机 Relay 的 Bearer Token 由 Tunnel Profile 自动注入。
- Mac 通过 STDIO 子进程连接本机 MCP，不需要 HTTP Bearer Token。

因此，如果界面提供 `None` / `No authentication`，本项目选择不添加额外的服务器认证。

**不要把 Runtime API Key、Admin API Key 或 DC_CLIENT_TOKEN 填进 ChatGPT 的认证框。**

如果当前 Workspace 的认证策略强制要求 OAuth 或其他认证方式，而界面没有无认证选项，先停止创建并核对 Workspace 策略，不要用 Runtime API Key 代替。

### 6.4 确认风险提示并创建

阅读风险提示，确认信任当前 MCP 服务。

勾选：

```text
I understand and want to continue
```

点击：

```text
Create as a plugin
```

ChatGPT 会连接 Tunnel 并发现 MCP 工具。

检查工具列表是否包含：

- `list_devices`
- `device_status`
- `list_directory`
- `read_file`
- `write_file`
- `run_command`
- `start_background_task`
- `list_tasks`
- `get_task_status`
- `read_task_logs`

工具数量和描述以当前仓库实际发布的 MCP Server 为准。

### 6.5 创建 Mac 插件

用同样流程再创建一个插件：

| 字段 | 填写内容 |
|---|---|
| Name | `Chengxu Mac` |
| Connection | `Tunnel` |
| Tunnel | 选择或粘贴 Mac Tunnel ID |
| Authentication | 本项目不额外输入 API Key |

Windows 与 Mac 插件分别对应两台电脑，不能选择错 Tunnel ID。

### 6.6 验证 ChatGPT 是否真的连通

创建完成后，打开一个新的 ChatGPT Web 对话，选择刚刚创建的插件。

先执行只读测试：

```text
调用 list_devices，列出当前已连接的本机设备。
```

预期结果：

- 使用 `Chengxu Windows`：看到 Windows 设备 `device-a`。
- 使用 `Chengxu Mac`：看到 Mac 设备 `macos-local`。

再执行只读目录测试：

```text
调用 list_directory，列出当前 Workspace 的根目录。
```

确认返回的是对应电脑的本机目录。

最后再测试文件读取。写文件、命令执行和后台任务会触发本机授权流程，必须由本机用户确认。

**只有 ChatGPT 实际成功调用了 `list_devices`，才算完成整条链路。**仅仅看到 Tunnel 进程或 `/healthz` 成功，不代表 ChatGPT 已经能调用工具。

---

## 7. 日常如何使用两个版本？

两个插件会同时出现在 ChatGPT 的工具 / Apps 选择界面中。

| 想操作什么 | 选择哪个插件 |
|---|---|
| Windows 本机工程、文件、编译和日志 | Chengxu Windows |
| Mac 本机工程、Xcode、iOS 项目 | Chengxu Mac |

例如：

```text
请使用 Chengxu Windows：
列出当前 Workspace 中的工程目录。
```

或者：

```text
请使用 Chengxu Mac：
检查当前 iOS 工程的 Git 状态和最近一次构建日志。
```

不要把 Windows 本机路径交给 Chengxu Mac，也不要把 Mac 路径交给 Chengxu Windows。

执行 Shell 命令、修改文件和启动后台任务时，仍然遵循本机授权和 Workspace 边界。

---

## 8. 常见故障排查

| 现象 | 常见原因 | 处理方法 |
|---|---|---|
| ChatGPT 没有 `Add custom MCP server` | 套餐或 Workspace 权限不支持 | 检查套餐、Workspace 管理策略和创建 MCP 插件权限 |
| Platform 能看到 Tunnel，ChatGPT 看不到 | Tunnel 没有关联目标 ChatGPT Workspace | 回到 Platform Tunnels 检查 Workspace association |
| Tunnel 下拉列表没有目标项 | 操作者缺少 Tunnels Read + Use，或权限尚未传播 | 检查角色权限；等待权限传播；必要时重新登录 |
| 创建 Tunnel 后暂时不可用 | 新 Tunnel 仍在传播 | 等待 25–30 秒再试 |
| `tunnel-client doctor` 返回 403 | Runtime Key 缺少 Read 或 Use | 创建 Restricted Key，授予 Tunnels Read + Use |
| 把 Admin API Key 用作 Runtime Key | 凭据类型混用 | 长期运行只使用 Runtime API Key |
| Windows 提示找不到 tunnel-client.exe | 下载位置或文件类型错误 | 使用完整客户端 ZIP，检查 `tools/tunnel-client/tunnel-client.exe` |
| Windows `/healthz` 成功但 `/readyz` 失败 | 进程活着，但 Tunnel 尚未就绪或 MCP 目标不可用 | 检查 Profile、Relay、Tunnel 日志和权限 |
| Windows Relay 返回 401 | 本机 DC_CLIENT_TOKEN 或 Profile Header 不正确 | 检查 `client.cmd` 和示例 Header；确认本机凭据未被误删 |
| Mac 安装器提示 Tunnel ID 无效 | 输入了错误 ID 或多余空格 | 复制完整 `tunnel_...` ID |
| Mac LaunchAgent 已启动但不 Ready | Runtime Key、Tunnel 权限或本机 MCP 启动失败 | 检查 Keychain、`doctor` 输出和 `tunnel-client.stderr.log` |
| ChatGPT 能发现插件但工具调用失败 | 本机 Tunnel Client 已停止或未 Ready | 保持本机服务运行，重新检查 `/readyz` |
| 工具列表缺少新工具 | ChatGPT 缓存了旧工具元数据 | 在插件管理界面刷新工具列表 |
| 企业 Tunnel 在 Platform 可见但 ChatGPT 不可见 | Platform Organization 与 ChatGPT Workspace 未正确关联 | 检查 Workspace association；必要时联系 OpenAI 账号团队 |

### Windows 常用检查

```powershell
Invoke-RestMethod http://127.0.0.1:8765/healthz
Invoke-RestMethod http://127.0.0.1:8088/healthz
Invoke-RestMethod http://127.0.0.1:8088/readyz
```

日志目录：

```text
02_Development/logs/
```

Runtime API Key 重置入口：

```text
02_Development/Reset-Chengxu-ApiKey.cmd
```

### macOS 常用检查

```zsh
launchctl print "gui/$(id -u)/com.dlobster.chengxu.tunnel-client"
curl -fsS http://127.0.0.1:18088/readyz
tail -n 100 "$HOME/Library/Logs/Chengxu/tunnel-client.stderr.log"
```

如果需要重新配置同一 Tunnel 的 Runtime API Key，重新运行安装器，在 Keychain 复用提示处选择 `N`，输入新密钥。

---

## 9. 安全说明

1. OpenAI Runtime API Key 不提交 Git。
2. Windows 本机 `DC_CLIENT_TOKEN` 不提交 Git。
3. Windows DPAPI 文件不提交 Git。
4. macOS Keychain 不导出到仓库。
5. 真实 Tunnel Profile 不提交 Git，只提交 `.example.yaml`。
6. 日志、数据库、Workspace、客户工程不提交 Git。
7. 不把本机 MCP Relay 暴露到公网或局域网监听。
8. OpenAI tunnel-client 只通过出站 HTTPS 访问 OpenAI。
9. Workspace 限制文件工具访问范围，但不是 OS 级沙箱。
10. Shell 命令和后台任务仍应保留本机授权。

---

## 10. 官方链接

### OpenAI Platform

- [Tunnels 管理](https://platform.openai.com/settings/organization/tunnels)
- [Runtime API Keys](https://platform.openai.com/settings/organization/api-keys)
- [Admin API Keys](https://platform.openai.com/settings/organization/admin-keys)
- [Organization Roles](https://platform.openai.com/settings/organization/people/roles)
- [Organization Groups](https://platform.openai.com/settings/organization/people/groups)

### OpenAI 官方客户端

- [tunnel-client 源码与说明](https://github.com/openai/tunnel-client)
- [tunnel-client 最新 Release](https://github.com/openai/tunnel-client/releases/latest)
- [Tunnel Permissions / Roles / Groups](https://github.com/openai/tunnel-client/blob/master/docs/permissions.md)
- [Tunnel Onboarding Guide](https://github.com/openai/tunnel-client/blob/master/docs/onboarding.md)

### ChatGPT

- [ChatGPT 自定义 MCP 连接官方帮助](https://help.openai.com/en/articles/12584461-connecting-custom-mcp-servers-in-chatgpt)
- [OpenAI Secure MCP Tunnel 官方指南](https://developers.openai.com/api/docs/guides/secure-mcp-tunnels)

---

## 完成标准

整条链路需要同时满足：

- [ ] Platform 中存在正确的 Tunnel。
- [ ] Tunnel 已关联目标 Platform Organization 和 ChatGPT Workspace。
- [ ] Runtime API Key 具有 Tunnels Read + Use。
- [ ] Windows / Mac 对应本机 Agent 已启动。
- [ ] 本机 tunnel-client 已达到 `/readyz` 成功。
- [ ] ChatGPT Web 中已创建正确的自定义 MCP 插件。
- [ ] ChatGPT 已发现 MCP 工具。
- [ ] ChatGPT 实际成功调用 `list_devices`。

以上全部通过，才可以宣称该电脑已经完成 Chengxu + OpenAI + ChatGPT 的端到端接入。