# kook-notify：Codex CLI 支持设计讨论

状态：用户已确认方案，代码已实现；Windows 验证结果及剩余边界见文末。尚未发布或安装到用户正式配置。

## 已确认范围

- 在现有 Claude Code 插件基础上增加 Codex 支持。
- Codex 的目标使用场景为 Windows、Linux 上的 CLI。
- 本次不以桌面端、IDE 或云端为验收目标。
- 继续使用 Bash、curl、jq；除非后续发现必须迁移的原因，否则不迁移到 Node.js。

## 已确认的产品行为

- 通知覆盖长回合结束、权限审批，以及 Codex 主动提问和等待回答；结构化提问与普通文字提问采用不同检测方式。
- 按一轮响应结束通知，文案为“本轮结束”，不推断整个用户目标已经完成。默认阈值为 60 秒，可配置。
- 审批提醒与等待回答提醒立即发送，不受 60 秒阈值限制；同一次等待只提醒一次。
- 普通文字提问采用保守规则识别，接受少量误报、漏报。识别到明确要求选择、确认或补充信息时，发送“可能需要你回答”；不以单个问号作为充分条件。
- 默认消息包含设备前缀、项目名、平台、事件类型、适用时的耗时及会话短 ID；不发送 prompt、完整回答或命令正文。Codex 首版不解析会话标题；审批提醒带工具名称。
- Claude Code 与 Codex 默认共享 token、目标与阈值；支持项目覆盖和 `KOOK_DOTENV` 显式配置。全局配置存放在稳定用户目录。

## 分发决定

- 通过同一 GitHub 仓库的 Codex marketplace 分发；具体安装过程见下文。
- 用户已确认本文方案进入验证与实现。

## 改造前发现

- KOOK 发送已集中在 `scripts/push.sh`，可作为共享基础。
- 旧 `on-stop.sh` 默认阈值为 300 秒，README 和 `.env.example` 描述为 60 秒；已统一为 60 秒。
- 旧 dotenv 读取器不剥离行内注释，但配置示例包含行内注释；已修复读取器并将示例注释放到独立行。
- 会话标题读取依赖 Claude transcript 的 `ai-title` 记录。
- Windows 启动脚本时需要区分 Git Bash 与 WSL 的 `bash.exe`。

## 官方资料与验证边界

- [Codex Hooks](https://learn.chatgpt.com/docs/hooks)：支持 `UserPromptSubmit`、`Stop`、`PermissionRequest`；当前事件列表未列出 Claude 的 `Notification`。审批提醒不等同于所有等待用户场景。
- [插件打包](https://developers.openai.com/plugins/build/plugins)：支持插件声明 hooks 配置，插件 hooks 需要客户端信任。
- 本机检查结果：`codex-cli 0.154.0`，`hooks` 与 `plugins` 功能开启。
- 已使用本机 Codex 可执行文件、假模型与假 curl 进行隔离联调；未使用真实 KOOK 凭据进行投递验收。

## 等待回答的检测边界

- 结构化提问：0.154.0 的计划模式运行时已实测 `PreToolUse(request_user_input)` 在提问前运行，回答后有 `PostToolUse`。默认模式本身不允许调用该工具。测试用 app-server 协议驱动同一个 Codex 可执行文件，不是用真实模型手动操作 TUI 的验收。
- 普通文本提问：`Stop.last_assistant_message` 可提供最终回答文本，但没有明确的等待用户状态字段。用户已接受规则近似识别可能产生的误报、漏报；检测发生在本轮结束时，无法保证捕获中途发出的普通文字问题。
- [App Server](https://learn.chatgpt.com/docs/app-server#toolrequestuserinput) 的结构化用户输入请求属于客户端协议，不能据此认定普通 CLI 插件可以直接订阅，也不能解决普通文本是否在提问的语义判断。
- 检测时可以在本地检查回答文本；默认 KOOK 消息仍只发送已确认的元信息，不包含回答原文。

## Codex CLI 安装流程调查

本机 `codex plugin ... --help` 与 [官方命令参考](https://learn.chatgpt.com/docs/developer-commands) 已确认以下命令存在。以下是适配发布后的 GitHub 安装流程；本次只在隔离环境安装本地副本与模拟 Git 市场：

```sh
codex plugin marketplace add https://github.com/chen5541741/CCPlugins.git
codex plugin add kook-notify@MSPlugins
codex plugin list --marketplace MSPlugins --json
```

- 已增加 `.agents/plugins/marketplace.json`，仅列出已适配的插件，保留 Claude 原目录。
- 用户配置好 Bash、curl、jq 和 KOOK 配置后，在新的 Codex CLI 会话执行 `/hooks`，检查并信任插件 hooks。
- 更新按 `codex plugin marketplace upgrade MSPlugins` 再 `codex plugin add kook-notify@MSPlugins` 执行；隔离的本机 HTTP Git 市场已验证该流程会更新安装缓存。本地市场直接重新 add 即可，同版本文件变化也会刷新。
- 开发时可用 `codex plugin marketplace add "D:\rin\github\CCPlugins"` 注册本地仓库根目录，安装命令仍使用插件名与市场名。
- 安装流程无需发布到 OpenAI 公共插件目录，不涉及部署 MCP 服务。

## 实现方案

### 平台入口与共享逻辑

- 保留 Claude 的插件清单、marketplace 和事件入口。
- 新增 `.agents/plugins/marketplace.json`，市场名使用 `MSPlugins`，先只列出 `kook-notify`。
- 新增 `kook-notify/.codex-plugin/plugin.json`，显式引用 `hooks/codex.json`，不让 Codex 读取 Claude 的 `Notification` 配置。
- Codex 使用专用事件入口，将平台、事件、会话、回合和项目目录传给共享逻辑。平台身份显式指定，不依赖兼容环境变量猜测。
- 共享 KOOK 发送、配置读取、消息格式与计时辅助逻辑；`push.sh` 的独立调用方式继续可用。
- Windows 入口明确定位 Git Bash 并处理路径转换；Linux 使用 Bash。新增入口先检查依赖，错误信息给出缺少的程序，不擅自安装依赖。

### 计时、去重与错误处理

- 耗时按提交输入到本轮结束的墙钟时间计算，延续现有方式；等待审批或回答的时间也会计入。
- Codex 状态按平台、会话 ID、回合 ID 隔离，路径组件编码或哈希，不把原始输入直接拼入文件路径。
- 有稳定请求标识时按请求去重；缺少请求标识时，通过待回答状态及回答/新输入事件区分等待。同一回合内先后出现的两个不同问题不能被粗暴合并。
- 0.154.0 的 `PermissionRequest` 不带 `tool_use_id`，而拒绝后不发 `PostToolUse`。因此记录 `PreToolUse` 中的调用 ID，按工具及输入摘要关联审批；缺少关联时回退到待处理状态和代数。并行发起完全相同的工具输入而审批事件无 ID 时仍存在歧义，不能承诺准确区分每个并发请求。
- Claude `Notification` 是会话级事件，允许在 `Stop` 后出现；保持逐次发送，不套用 Codex 的回合关闭规则或缺少生命周期的去重。
- `Stop` 命中普通文字提问时，只发送“可能需要你回答”，不再对同一结束事件发送“本轮结束”。回答后继续工作的最终结束仍可产生正常长回合通知。
- 中断清理对应状态，不发送“本轮结束”；异常退出遗留状态按回合隔离并做过期清理。
- Windows `Interrupt` 走原生 PowerShell 取消标记路径，避免启动 Git Bash 超出 Codex 的 3 秒上限；Bash 和 PowerShell 对平台、会话、回合的 SHA256 标识一致。取消标记令后续事件直接退出，实体状态随过期清理删除。
- 通知 hook 不作审批决定，不续写或阻止任务。发送失败记录错误并正常返回；手动 `push.sh` 调用仍保留失败退出码。
- hook 入口吞掉 `push.sh` 的消息 ID 输出，遵守 Codex 输出协议；网络请求有超时，日志不记录 token 或回答全文。

### 配置与消息

- 全局配置使用 `~/.config/kook-notify/.env`，Windows 对应同一用户主目录下的 `.config/kook-notify/.env`，不放在插件缓存。
- 优先级：进程环境变量 > `KOOK_DOTENV` 文件 > 事件 `cwd` 下的项目 `.env` > `CLAUDE_PROJECT_DIR/.env` > 固定全局配置 > 旧插件配置回退。
- 读取器只处理 KOOK 配置项，校验值；示例把注释放在独立行，避免当前行内注释问题。
- 默认结束阈值统一为 60 秒，校验其为非负整数；0 表示所有正常回合结束均可通知。
- 提问规则在本地识别中英文明确的选择、确认、补充信息请求，尽量排除代码块、引用和教程式设问。无额外模型 API 调用。
- 示例：`[设备][项目] Codex 可能需要你回答 · 会话 abc123`。提示强度反映规则识别的不确定性。

## 实施顺序与验收

1. 做最小 CLI 探针：仅记录合成测试事件，验证 `UserPromptSubmit`、`Stop`、`PermissionRequest` 和结构化提问的 hooks 覆盖。探针不发送 KOOK 消息，不读取真实聊天正文，不写入正式用户配置。
2. 如果结构化提问不走预期 hooks，记录实际证据并重新评估接入方式；不把普通文本规则当作已经覆盖了结构化等待。
3. 打通 Codex 长回合通知，共享配置和发送逻辑，同时修正阈值与示例问题。
4. 加入审批、结构化提问和普通文字提问检测、去重与清理。
5. 增加 Codex 插件清单和 marketplace，验证安装、启用、hooks 信任、升级缓存与卸载，并更新双平台使用文档。

验收覆盖 Windows Git Bash 与 Linux；缺少任一环境时明确报告未验证项，不用另一平台测试替代。

- 59 秒、60 秒阈值边界，关闭通知，缺失开始状态。
- 短回合中的审批、结构化提问以及普通文字提问。
- 明确请求回答的正例；教程、自问自答、代码块、引用中的问号反例。规则测试不构成自然语言检测完全准确的承诺。
- 多会话并发、同一事件重复触发、同回合多个不同问题、回答后继续、中断和恢复。
- 网络失败、KOOK 失败响应及超时不影响 CLI 工作；hook 输出不污染协议。
- 中文、空格路径，Windows CRLF，配置覆盖与旧 Claude 配置兼容。
- Claude 现有通知回归；安装测试使用隔离配置，发送层默认使用替身，真实 KOOK 投递另行安排。

## 验证记录（2026-09-29）

- Windows：Git Bash 5.2.15、系统 PowerShell、Codex CLI 0.154.0。
- `tests/test_hooks.py`：22 项测试全部通过，覆盖 hook JSON 输入到假 HTTP 请求的公开边界，包括阈值、配置、Unicode 路径、并发重复事件、取消标记与 3 秒预算、Claude 停止后的通知、手动发送退出码及文本提问规则。
- `tests/probe_codex.py --plan --plugin`：安装真实插件到临时 CODEX_HOME，假模型调用结构化提问，在探针自动回答前检查通知已送达假 curl；回答后继续到 Stop。实际加载和执行插件 hooks 已通过。
- `tests/probe_codex.py --plan --plugin --approval`：假模型发起合成审批请求，探针确认提醒先到达，再拒绝执行；权限 hook 与随后 Stop 已通过。
- `tests/test_install.py` 与 `--git`：本地市场、回环 HTTP Git 市场的安装、启用、同版本内容刷新、卸载均通过。不修改正式 Codex 配置、不推送仓库。
- 新式根 `plugin.json` 的 OpenAI hooks 扩展在本机能安装但未加载；最终采用已实测有效的 `.codex-plugin/plugin.json` hooks 字段。`plugin-creator` 附带的旧静态校验器仍拒绝 hooks 字段，不能用它替代当前 CLI 的实际加载验证；其余基础清单字段已按生成器规范处理。
- 代码审查发现并修复 Claude `Stop` 后 Notification 丢失，以及同内容新一次提醒被过度去重的问题。
- 最终聚焦复核通过：Windows 原生中断处理独立实测 1.563 秒，Bash 与 PowerShell 状态键一致，中断后不再发送提醒。
- Linux 本机执行、真实模型的 CLI TUI 操作和真实 KOOK 投递尚未验收。已提供 Ubuntu/Windows 的 GitHub Actions 工作流，未推送或触发远程 CI。
