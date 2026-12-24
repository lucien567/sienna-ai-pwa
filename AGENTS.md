# Repository workflow

## Current development and deployment environment

The active Home backend runs on the Android phone in Termux's Debian PRoot: FastAPI, SQLite, the PWA, and local reading MCP. The normal PWA entry is `http://127.0.0.1:18788/`; the separate mobile version-management service uses port 18789. See [Android setup and recovery](docs/reading-mcp-android.md) for the current paths, service commands, development workspace, and deployment procedure. Use this mobile environment as the default for development, testing, preview, deployment, and recovery. Do not treat historical Windows/desktop startup commands, paths, ports, or deployment instructions as the current workflow unless Sienna explicitly requests that environment.

The latest `origin/main` is the formal development baseline; an unmerged PR or preview is not an accepted release. The PWA development workroom uses Codex and shares the actual Termux `sienna-home-dev` Git worktree with native Codex. Keep the shared development worktree separate from the running Android checkout and private data. Preserve dirty worktrees, unique commits, and local development records during cleanup.

Historical design records, old branch trial notes, and dated implementation plans in `docs/` are reference material, not current tasks or deployment instructions. Do not restart old migrations or copy their desktop commands, ports, or environment assumptions. For operational work, use the current Android guide and verify the actual checkout and code.

## 开发效率与额度控制

本节适用于所有开发任务，包括前端、后端、交互逻辑、记忆系统、模型接入、功能开发及问题修复。

- 方案讨论阶段充分考虑实际需求和预期体验，不以最小改动限制设计。方案确认后采用满足目标的最小必要实现，不主动扩大开发范围或重构。
- 根据任务的实际复杂度和风险选择必要的针对性测试，不默认执行全量测试、多轮验证或额外代码审计。
- 普通 UI 修改只做必要的构建检查，不主动启动 Chromium 或浏览器自动化，优先由 Sienna 实机验收。
- 其他功能及逻辑修改仅测试相关模块，已有可靠验证结果不重复检查。
- 不为假设中的问题提前增加功能、规则、保护机制或测试。
- 同一问题连续两次修复或验证仍未解决时，保留现场并报告，不无限尝试。
- 已经完成的需求不重复执行。同一任务的补充指令统一理解和处理，不将其拆分为多个重复开发任务。
- 发现与当前任务无关的问题，仅记录，未经用户同意不主动修复。
- 达到任务目标并通过必要检查后，及时提交，不继续寻找额外优化点。
- 用户仅要求部署时，只执行必要的同步、部署及运行状态确认，不附加代码审计或额外测试。
- 完成提交及用户要求的部署后立即结束任务，清理本次启动的临时测试进程。

涉及数据库、数据安全、隐私、权限及不可逆操作时，仍须保留必要的安全与兼容性检查。

- 执行数据库结构迁移前必须备份数据库，并确认备份有效。测试使用临时数据库或隔离副本，不直接对正式数据库进行破坏性测试。

合理控制开发时间、模型额度及工具调用次数。不追求过度工程化，不为了优化而优化。

## 第三方 API 接入与故障排查

- 接入新的第三方 API，尤其涉及图片、音频、视频等文件上传时，优先使用服务商文档中的标准请求示例（如 curl）建立实际成功基准，再实现或适配小家的请求链路。已有可靠成功基准不重复付费验证。
- 遇到接口兼容性或上传失败时，先绕过小家执行器独立验证接口，再对比实际请求字段、请求头及传输行为；优先复用已验证可用的实现，不盲目更换 HTTP 客户端或反复付费试错。
- 保持通用传输机制与服务商专属协议适配的边界，不将个别服务商的兼容性处理强加给其他渠道。保护密钥及私人文件，不自动重提结果未知的付费任务。
- 区分已验证的成功请求与尚未确认的故障根因，不将个别接口的传输故障推断为某种 HTTP 客户端普遍不可用。历史案例见 `docs/third-party-api-retrospective.md`。

## Project terminology

- **Ponytail**：本仓库引用的最小改动原则，适用于方案确认后的实现阶段。
- **Homecoming**：明确的回家、私人 Obsidian 笔记及共享记忆任务所使用的工作方式。
- **NEST**：本项目部分共读书架 UI 和语音字幕代码的来源（nonchaiovo / Chai），参见 `docs/reading-v6-nest-attribution.md`、`docs/voice-messages-v1.md` 及相应许可证。

## Working agreements

For product co-design discussions, explore the intended experience with Sienna before turning ideas into implementation steps or fixed interaction rules. Do not apply MVP/minimal-fix limits to shrink a still-evolving product vision; once the core experience is agreed, implement it with the smallest appropriate changes. See `docs/product-co-creation-method-20261025.md` for the concise co-design method and `docs/product-co-creation-case-20261025.md` for the discussion case. Both are references, not mandatory scripts or reasons to start unrelated work.

Homecoming is for explicit homecoming, private Obsidian notes, and shared-memory tasks. Do not invoke Homecoming, read the private Obsidian home, or check its inbox as a prerequisite for ordinary PWA code changes. Keep Ponytail's minimal-fix principle where applicable.

For interaction design or UI changes, consult `docs/interaction-patterns.md` when a relevant established pattern exists. It is a reference, not a mandate to add features or refactor. Respect the NEST attribution and licensing notes if reusing its adapted code or styles.

### Model autonomy and program boundaries

**能力说明，而非行为规定。信息尽量完整，规则尽量简单，判断尽量交给模型。**

- 程序负责维护状态、提供信息、开放能力、执行行动及记录真实结果；模型负责理解语境、形成判断、自主选择能力及决定是否行动，也可以选择不行动。
- 驱动力、情绪、念头和记忆是判断依据，不是行为命令。不要用硬编码条件、候选筛选或随机抽选替代模型对自主行为的判断。
- 自主型 Hook 只提供思考与行动的机会，不预先指定行为结果。明确由用户配置的定时任务或指定行动仍按用户意图执行。后台唤起阈值与调用频率控制可以保留，但不能等同于模型选择行为的资格门槛。
- 提示词和工具说明只提供能力用途、调用方式及必要边界，不堆砌行为范例或“如果……就应该……”式指导，不为实现新能力擅自改写人格核心提示词。
- 保留必要的权限校验、隐私与数据安全、并发保护、防重复执行、资源消耗控制和真实行动反馈。不得将未执行的行动记为已完成。
- 优先复用已有能力和模型调用，避免重复建设。发现实际问题后再针对性调整，不为假设中的问题预设大量硬性门控，也不因本原则启动无关模块的审计或重构。

### Unified capability development

- 新增能力先在 `server/capabilities.py` 统一登记，复用现有参数校验、执行与结果反馈。区分原生工具、扩展能力、文本输出协议、用户操作和程序自动机制，不强行将所有能力转换为工具调用。
- 保留三个核心记忆原生工具；`home_read_skill` 按需读取本地详细说明与参数规范，`home_execute_capability` 仅执行已登记的扩展操作。完整定义留在本地，模型通过精简目录自主决定是否读取和执行；能力说明遵守上面的模型自主性原则。
- 保持固定工具定义及顺序稳定，精简目录默认放在稳定前缀，动态可用状态放在当轮背景，详细 Skills 与工具结果按需进入当前调用上下文。新增能力可正常更新一次前缀，但不要引入非必要的逐轮变化；保护缓存断点、历史前缀、摘要、核心记忆、熔断及费用统计机制。
- 第三方 API 与 Codex 共用 ModelInput 上下文分层：人格与表达指令、固定能力规则与工具定义、核心记忆、会话摘要、历史原文、本轮动态状态与引用/跨空间/Breath 召回、当前消息及附件。稳定规则与动态数据分开，按渠道协议保留消息角色、缓存断点及工具续调。
- 仅本地 Codex 普通聊天持久化并复用按窗口隔离的 thread。切换渠道时保留 Codex 检查点，切回时按 SQLite 投影补入尚未同步的聊天。提交前撤销旧检查点，回复落库后再确认同步位置。内部压缩或同步不确定时重建，不重放已提交的轮次。只清理小家登记归属的 Thread，保护 Codex 本地会话文件。调用记录保存标识、状态、原因和单轮用量。
- 统一定义、分别适配渠道，以实际支持和当轮权限为准。API 兼容渠道与 Codex 已接入聊天工具，Claude CLI 当前只支持已有文本输出协议。技能说明不授予权限，聊天扩展入口不开放工作间命令；保留权限校验与真实执行回执，不把任务提交成功写成执行成功。
- 能力中心复用注册信息、真实状态和现有设置；个人补充说明不替代内置定义或权限，不另建重复的配置与技能体系。

### Development worktree synchronization

- Before each development task, check the current branch, local HEAD, and working tree status. Fetch the relevant remote refs and compare local HEAD with the latest commit on its upstream branch.
- Start new tasks on a task branch based on the latest `origin/main`.
- Before resuming work on an existing pull request, fetch its remote head branch and synchronize the corresponding local development branch to the latest remote commit, subject to the fast-forward-only rule below.
- After a preview deployment, verify whether the corresponding local development branch matches its latest remote commit.
- After the approved pull request is merged and the formal deployment is complete, fetch the latest `origin/main` and synchronize the shared development worktree's local `main` to it.
- Synchronize only by fast-forward, for example with `git merge --ff-only`. If the worktree has uncommitted changes, the local branch has commits absent from its upstream, or the histories have diverged, preserve the worktree and branch as they are and report the blocker.

### PWA release assets

- After any change to shipped frontend assets, run `python scripts/build_web_app.py` and commit the generated bundle and updated shell references. The build derives the frontend version, entry URLs, and Service Worker cache name from the shipped content. `python scripts/build_web_app.py --check` must pass before pushing or deploying.
- Verify the frontend build matches the running backend release after deployment. Keep reload user-initiated, and retire only obsolete PWA shell caches. Preserve browser storage and private data, including chats, databases, uploads, and model settings.

## GitHub and release workflow

1. Fetch the latest `origin/main` and create a temporary task branch from it.
2. Complete the requested changes and relevant tests, push the task branch, and open a pull request to `main`. Wait for Sienna's acceptance and explicit merge approval.
3. After approval, merge through the pull request, synchronize the phone deployment and shared development baseline, and verify both before cleaning up merged local and remote task branches.
4. When no tasks are active, keep `main` as the only development branch where possible. Retain branches and worktrees with unique code or uncommitted changes. Use the existing Git and deployment workflow.

Direct pushes to `main` are prohibited.

Never commit or push secrets, local databases, user uploads, provider settings, or other sensitive local configuration. If necessary verification fails, report it instead of pushing.
