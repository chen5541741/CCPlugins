# kook-notify

通过 KOOK Bot 将 Claude Code、Codex CLI、Antigravity 的长回合结束、异常中断及需要用户介入的事件推送到频道或私聊。运行时使用 Bash、curl、jq，无 Node.js、Python 或 MCP 服务依赖。

## 运行环境

- Linux：Bash、curl、jq，以及系统 coreutils/findutils。
- Windows：Git for Windows（Git Bash、curl、coreutils）、jq、系统 PowerShell。Codex 可以从 PowerShell 启动，不必从 Git Bash 启动。Antigravity 适配当前仅支持 Linux/macOS。
- Codex：本机验证版本为 **0.154.0**。旧版本需先检查 `codex plugin --help` 和 `/hooks` 是否可用；不承诺兼容未验证版本。
- Windows 的启动器从 Git 路径、Git for Windows 注册表及常见安装目录定位 Git Bash，避免误用系统 WSL 的 `bash.exe`。特殊安装位置可设置环境变量 `KOOK_GIT_BASH` 为 Git Bash 的绝对路径。

在实际运行 Codex 的环境检查 `git --version`、`curl --version`、`jq --version`；缺少依赖时按系统包管理方式安装。插件不自动安装系统依赖。

## Claude Code 安装

在 Claude Code 会话内执行：

```text
/plugin marketplace add https://github.com/chen5541741/CCPlugins.git
/plugin install kook-notify@MSPlugins
```

现有 Claude marketplace 与插件入口保留；本版本将结束文案统一为“本轮结束”，默认阈值统一为 60 秒。

## Codex CLI 安装

以下 GitHub 安装命令要求包含本次适配的版本已发布到仓库。在系统终端执行（不是 Codex 会话内的斜杠命令）：

```sh
codex plugin marketplace add https://github.com/chen5541741/CCPlugins.git
codex plugin add kook-notify@MSPlugins
codex plugin list --marketplace MSPlugins --json
```

第一步注册市场，第二步安装插件。安装状态中应有 `installed`、`enabled` 为真。市场清单为 `.agents/plugins/marketplace.json`，Codex 插件清单为 `kook-notify/.codex-plugin/plugin.json`，只加载 `hooks/codex.json`。

本地开发可用仓库根目录替换 GitHub 地址，例如 PowerShell：

```powershell
codex plugin marketplace add "D:\rin\github\CCPlugins"
codex plugin add kook-notify@MSPlugins
```

Linux 同样接受本地仓库绝对路径。若已注册同名远程市场，先用 `codex plugin marketplace list` 核对来源，选择需要使用的来源，不混用同名市场。

填好下文 KOOK 配置后启动新的 `codex` 会话，输入：

```text
/hooks
```

检查并信任 `kook-notify` 的各事件处理器。**安装、启用插件不会自动信任 hooks**；定义变化后可能需要再次审阅。若用户曾关闭功能，在 `~/.codex/config.toml` 中将现有 `[features]` 下的 `hooks`、`plugins` 设为 `true`，不要重复添加同名 TOML 表。

更新远程市场与重新安装：

```sh
codex plugin marketplace upgrade MSPlugins
codex plugin add kook-notify@MSPlugins
```

再启动新会话并检查 `/hooks`。本地市场无需 Git 快照升级，修改源文件后重新运行 `codex plugin add` 即可；0.154.0 已隔离验证同版本重装会刷新文件，以及回环 HTTP Git 市场的升级流程。

卸载插件：

```sh
codex plugin remove kook-notify@MSPlugins
```

这不删除共用 KOOK 配置；如不再需要市场，再执行 `codex plugin marketplace remove MSPlugins`。

## Antigravity 安装（Linux / macOS）

Antigravity 插件清单位于 `kook-notify/.antigravity-plugin/plugin.json`，生命周期钩子位于 `kook-notify/hooks.json`，与 Claude Code、Codex 共存且互不干扰。当前仅支持 Linux/macOS。

从本地仓库目录安装：

```sh
agy plugin install /path/to/CCPlugins/kook-notify
agy plugin list
```

仓库发布后也可从 GitHub 子目录安装：

```sh
agy plugin install https://github.com/chen5541741/CCPlugins/tree/main/kook-notify
```

安装后插件落盘到 `~/.gemini/config/plugins/kook-notify/`，对 Antigravity CLI / App / IDE 全局生效。在 `agy` 会话内可运行 `/hooks` 查看已加载的钩子；启用、禁用或卸载使用：

```sh
agy plugin enable kook-notify
agy plugin disable kook-notify
agy plugin uninstall kook-notify
```

本地验证清单与钩子结构：

```sh
agy plugin validate ./kook-notify
```

> 多工具仓库中 `agy plugin validate` 会对 Claude 专用的 `hooks/hooks.json` 输出一条预期内的 warning，不影响安装和加载。

## KOOK 配置

将 `.env.example` 复制到下列位置之一并填写凭据：

| 位置 | 用途 |
|---|---|
| `~/.config/kook-notify/.env` | 三个平台共用的全局配置，不随插件升级覆盖 |
| 项目工作目录下的 `.env` | 覆盖该项目的目标、阈值等 |
| `KOOK_DOTENV` 环境变量指定的文件 | 显式指定独立配置 |

Windows 全局路径通常是 `%USERPROFILE%\.config\kook-notify\.env`；Git Bash 的 `HOME` 若被自定义，则按其实际值。无需将 token 写入 marketplace、插件清单或 Codex config.toml。

```ini
KOOK_BOT_TOKEN=你的机器人令牌
KOOK_TARGET_TYPE=channel
KOOK_TARGET_ID=频道ID
KOOK_NOTIFY=1
KOOK_NOTIFY_THRESHOLD=60
KOOK_NOTIFY_QUESTIONS=1
KOOK_NOTIFY_SUBAGENT=skip
KOOK_NOTIFY_DIY=Work-PC
```

优先级按字段为：**进程环境变量 > KOOK_DOTENV 文件 > hook 的 cwd/.env > CLAUDE_PROJECT_DIR/.env > 全局配置 > 旧插件配置回退**。旧回退包含 `CLAUDE_PLUGIN_ROOT/.env`、`PLUGIN_ROOT/.env`、脚本目录及其上级的 `.env`。保留旧配置可继续使用，但建议迁移到全局位置。

读取器只处理已知 KOOK 设置，不执行 `$()`、反引号或变量展开。支持 CRLF、首尾引号和未加引号值中以空白分隔的行内注释。显式空值也算已设置，不从低优先级文件补齐。

阈值为 0–999999999 的整数秒，仅约束本轮结束通知。`KOOK_NOTIFY=0` 关闭全部 hook 通知；`KOOK_NOTIFY_QUESTIONS=0` 仅关闭 Codex 与 Antigravity 的普通文字提问检测；`KOOK_NOTIFY_SUBAGENT` 控制子代理会话通知策略：

- `skip`（默认）：跳过子代理的常规结束与普通文字提问通知，仅在子代理需要权限审批、发起结构化提问、发出注意提醒或异常中断时推送，并在消息中标注 `[Subagent]`（如有名称则标注 `[Subagent: <名称>]`）。主会话正常结束通知不受影响。
- `tag`：保留全部子代理通知，并在消息中显式标注 `[Subagent]` 以区分主会话。
- `off`：彻底屏蔽子代理的所有事件通知。

## 通知行为

| 场景 | Codex CLI | Claude Code | Antigravity |
|---|---|---|---|
| 用户提交输入 | 开始计时，按 session/turn 隔离 | 开始计时，按 session 隔离 | `PreInvocation`（仅 `invocationNum == 0`）开始计时；等待子代理/后台任务唤醒时延续原计时 |
| 本轮结束 | 达到阈值才提醒 | 达到阈值才提醒 | `Stop` 正常结束且全部空闲（`fullyIdle != false`）达到阈值时提醒；主会话挂起等待后台/子代理（`fullyIdle == false`）时不提前误推 |
| 异常中断 | — | — | `ERROR` / `MAX_INVOCATIONS` / `MAX_FORCED_INVOCATIONS` / `MAX_TOKEN_BUDGET_EXCEEDED` / `TERMINAL_CUSTOM_HOOK` 立即提醒 |
| 权限审批 | `PermissionRequest` 立即提醒 | 沿用 `Notification` 注意提醒 | 暂不支持（Antigravity 原生暂无对应 hook 事件） |
| 结构化提问 | `request_user_input` 执行前立即提醒，返回后解除等待 | 沿用原生 `Notification` | `PreToolUse(ask_question)` 立即提醒，`PostToolUse` 解除等待 |
| 普通文字提问 | 结束时用保守规则识别，立即提醒 | 不额外识别 | 结束时读取 `transcript_full.jsonl`（回退 `transcript.jsonl`）末条回复，用保守规则识别 |
| 用户中断 | 清理本轮状态，不发结束通知 | 下一次提交输入重置计时 | `Stop(terminationReason=USER_CANCELED)` 清理状态，不发结束通知 |
| 子代理识别 | 原生字段或 `transcript_path` 首行 `session_meta` | `agent_id` / `agent_type` / `agent_transcript_path` | `rootConversationId`、环境变量及本地 `GetConversation` 兜底 |

“本轮结束”不表示整个用户目标已经实现。耗时为提交输入到结束的墙钟时间，包含审批与回答等待。

示例：

```text
[Work-PC][my-project] Codex 本轮结束 · 2m15s · 会话 abc12345
[Work-PC][my-project] Codex 需要权限审批 · Bash · 会话 abc12345
[Work-PC][my-project] Codex [Subagent: Tesla] 需要权限审批 · Bash · 会话 def67890
[Work-PC][my-project] Codex 需要你回答 · 会话 abc12345
[Work-PC][my-project] Codex 可能需要你回答 · 会话 abc12345
[Work-PC][my-project] Antigravity 本轮结束 · 2m15s · 会话 abc12345
[Work-PC][my-project] Antigravity 异常中断 · 执行出错 · 会话 abc12345
[Work-PC][my-project] Antigravity [Subagent] 需要你回答 · 会话 def67890
```

Codex 不解析会话标题，不向 KOOK 发送问题、回答或命令正文。Claude 保留从 transcript 获取会话标题的兼容行为；Antigravity 在 hook 环境提供本地 Language Server 地址与 CSRF 令牌时，仅查询 `annotations.title`（不读取原始用户 prompt），不可用时优雅降级不显示标题。

普通文字识别覆盖中英文明确的选择、确认、补充信息请求，尽量排除引用及代码块。它有误报、漏报，且只检查本轮结束时的最终回答，不能监听任意中途文字。结构化提问只在宿主允许调用该工具时生效；0.154.0 默认模式不允许 `request_user_input`，计划模式已用隔离运行时探针验证。

Codex 同一次等待去重；同一个结束事件只发送提问提醒或结束提醒之一。Claude 的 `Notification` 没有可靠的请求/回答配对，沿用逐次发送行为，避免丢掉停止后的空闲提醒或同内容的新一次审批。

请求失败只记录简短诊断，不阻止 CLI。为了避免服务端已接收但响应丢失时重复推送，发送失败不自动重试。状态存放在 `~/.cache/kook-notify/state`，过期状态在后续提交输入时清理。测试可通过环境变量 `KOOK_STATE_DIR` 隔离状态。

## 手动发送

在插件目录中使用 Bash：

```sh
bash scripts/push.sh "测试消息"
bash scripts/push.sh --type dm --target USER_ID "测试私聊"
```

手动调用成功输出 `msg_id`，失败退出码为 1；hook 包装层吞掉该输出并保持非阻断行为。

KOOK 客户端开启开发者模式后可右键复制频道或用户 ID。Bot 与私聊目标需要共享服务器。令牌在 [KOOK 开发者后台](https://developer.kookapp.cn/app/index)获取。

## 开发验证

测试需要 Python 3（仅开发依赖），不会使用真实 KOOK 凭据。发送边界通过假的 curl 验证，并在运行前检查替身已生效。

```sh
python tests/test_hooks.py -v
python tests/test_install.py
python tests/test_install.py --git
python tests/probe_codex.py --plan --plugin
python tests/probe_codex.py --plan --plugin --approval
```

安装测试和运行时探针需要 Codex CLI。探针使用本机 HTTP 假模型、隔离的 CODEX_HOME、合成问题和自动回答，不调用 OpenAI API。仅在这个临时测试环境中绕过生成的 hooks 信任；正常安装必须经过 `/hooks`。

详细设计与验证边界见 [Codex 支持文档](docs/codex-support.md)。
