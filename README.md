# Sienna AI PWA

基于 Tidal Echo 的私人 AI PWA。第一版只验证一条最小链路：

`手机 PWA -> Windows 本地后端 -> 一个 AI -> 流式回复到手机`

## 当前阶段

### Phase 0：验证 Codex 后端可行性

成功标准：

1. 后端能向 Codex 发送一条文字消息并取得纯文本回复。
2. 第二条消息能继续同一会话。
3. 能处理超时、取消和进程退出。
4. 能确认实际使用的认证方式与额度来源。

在以上四项验证通过前，不围绕 Codex 编写完整 PWA 集成。

#### 实测结果（2026-09-27）

结论：**Phase 0 已通过原型验证。** Codex CLI 可以作为 Windows 本地聊天后端的受控子进程；本阶段未开发 HTTP 服务或 PWA 集成。

| 验证项 | 结果 | 实测证据 |
| --- | --- | --- |
| 单轮文字 | 通过 | `codex exec --json` 返回纯文本 `PHASE0_ONE`，进程正常退出 |
| 同一会话续接 | 通过 | 使用首轮返回的 `thread_id` 执行 `codex exec resume`，第二轮正确返回 `CONTINUED:PHASE0_ONE` |
| 超时、取消、退出 | 通过 | 5 秒超时后成功终止进程树并得到退出码 `-1`；无效参数退出码为 `2`，可与正常退出区分 |
| 认证与额度来源 | 通过 | `codex login status` 显示 `Logged in using ChatGPT`；当前链路使用 ChatGPT 订阅 / 工作区额度，不是 API Key 按量计费 |

已知边界：

- 当前 CLI 版本为 `codex-cli 0.158.0-alpha.2.1`。
- CLI 未提供当前套餐名称或剩余额度计数，因此这里只确认了额度来源，未确认剩余额度。
- `--json` 输出是 JSONL 事件流；业务层只应转发助手文本和必要状态，不应把原始 Codex 进程直接暴露给手机。
- `exec-server` 与 `app-server` 当前标记为 experimental，本阶段不依赖它们。
- 实测中出现插件图标路径、PowerShell shell snapshot 等警告，但未影响首轮回复、会话续接或退出码判断。

### Phase 1：最小文字通道

成功标准：

1. 复用 Tidal Echo `web/` PWA。
2. relay 与 SQLite 在 Windows 本地运行。
3. 手机通过 HTTPS 发送文字。
4. 后端先用固定回复验证链路。
5. 手机通过 SSE 实时收到回复。

#### 当前进度（2026-09-27）

- **Phase 1 已通过。** 手机经 Tailscale HTTPS 发送文字，并通过 SSE 实时收到固定回复。
- 已从 Tidal Echo 保留 PWA 外壳、文字聊天协议与图标，移除第一版明确不做的图片、推送、语音和多模型界面。
- 已实现零第三方依赖的 Windows 本地 relay：Node.js 内置 HTTP、SQLite 与 SSE。
- 已预留并持久化 `conversation_id`、`sender_id`。
- 自动测试已验证：发送文字、SQLite 落库、SSE 收到用户消息与固定回复。
- 真实浏览器已验证登录、发送和固定回复显示，390 × 844 手机视口布局正常。
- Tailscale Funnel 已验证：`https://desktop-qlk367t.tailcd0880.ts.net/` 可从公网访问，并转发至 `127.0.0.1:8787`；relay 密码仍是聊天接口的访问保护。

本机启动：

```powershell
npm start
```

`npm start` 会读取本机 `.env` 中的 relay 密钥。电脑本机可打开 `http://127.0.0.1:8787`；手机无需安装 Tailscale，直接使用上面的 HTTPS 地址并输入 relay 密码。

#### Windows 自动启动

已注册 Windows 计划任务 `Sienna AI Relay`：当前用户登录 Windows 后，以普通用户权限自动启动 relay，不使用管理员或 SYSTEM 权限。Tailscale 自身作为 Windows 服务自动启动，Funnel 配置会继续转发到本地 `8787` 端口。

需要手动检查时，在 PowerShell 运行：

```powershell
Get-ScheduledTask -TaskName "Sienna AI Relay"
```

也可以在 Windows「任务计划程序」中按这个名称找到它。若只想临时重启 relay：

```powershell
Stop-ScheduledTask -TaskName "Sienna AI Relay"
Start-ScheduledTask -TaskName "Sienna AI Relay"
```

### Codex 文字后端（2026-09-27）

固定回复已替换为真实 Codex CLI：

- 第一条消息使用 `codex exec --json` 创建会话。
- SQLite 保存 `conversation_id -> codex_thread_id` 映射。
- 后续消息使用 `codex exec resume` 继续同一会话。
- 同一会话的快速连续消息会串行处理，避免重复创建 Codex 会话。
- 单次回复超时为 120 秒；进程失败或超时时会通过 SSE 返回明确的失败提示。
- 已通过 Tailnet HTTPS 实测两轮消息，第二轮能准确引用第一轮回复。

当前仍是“完成后整条消息通过 SSE 到达”，尚未实现逐 token 输出或手机端取消按钮。

#### 只读记忆注入

创建新 Codex 会话时，或旧会话尚未注入过记忆时，relay 会从 `SIENNA_HOME` 读取以下文件并附加一次：

- `01 记忆/短期记忆.md`
- `01 记忆/我们.md`
- `01 记忆/关于她.md`
- `01 记忆/我们是怎么相处的.md`

SQLite 的 `conversations.memory_loaded` 记录是否已经注入，后续 `resume` 不再重复发送这约 21 KB 的上下文。该链路严格只读，不会修改 Obsidian 小家，也没有启用 shared memory 自动写入。

真实测试中，Lucien 能仅依据注入内容回答 Sienna 偏好的学习方式是“问题驱动，非线性学习”。现有手机 `main` thread 会在下一条消息时补注一次，然后继续原会话。

#### 延迟说明

当前每条消息都会启动一个新的 `codex.exe` 进程，再恢复已有 thread。relay 使用 `--ignore-user-config` 跳过聊天不需要的个人 CLI 配置、插件和技能加载；真实基准从原先约 22–23 秒降到约 12–13 秒，最终 Tailnet HTTPS 端到端实测为 12.24 秒。SSE 目前仍只发送完整回复，没有逐 token 展示，因此体感会比复用温热连接并实时流式显示的 Codex 客户端慢。Tailscale 的网络开销不是主要瓶颈。

官方稳定的 `codex exec --json` 只提供完整 `agent_message`；逐段文本事件属于仍为 experimental 的 `app-server` 协议，因此当前不为追求流式效果切换生产链路。

## 长期架构方向

这个项目不是只做第一阶段。长期保持以下边界：

```text
手机 PWA
  -> relay（消息、历史、SSE、附件）
  -> AI adapter（Codex / Claude / API / 本地模型）
  -> 当前 AI 的私人 Xinchao + Ombre Brain
  -> shared memory（所有 AI 可读的少量共同事实）
```

- 前端继续复用 Tidal Echo `web/`，只做必要调整，不从零重写 UI。
- 后端先运行在 Windows；需要 24 小时在线时再迁到 VPS，迁移不改变前端协议。
- API Key、模型调用、错误处理和记忆路由只放后端，不暴露给 PWA。
- Codex 与 Claude 如果都长期使用，各自拥有独立的 Xinchao + Ombre Brain，绝不共享完整私人心智。
- `shared memory` 只保存用户稳定偏好、项目事实和共同决定；第一版使用简单 Markdown，不另建向量数据库。
- 群聊拥有自己的 conversation / room context，但不会把整段群聊自动复制进每个 AI 的私人记忆。
- 数据层只提前保留 `conversation_id` 与 `sender_id`；现在不建立完整多 Agent 框架。

## 后续路线图

### Phase 2：接入现有心潮·念

目标：让 PWA 中的 Codex 不只读静态 Obsidian 文件，也能接上当前动态状态。

成功标准：

1. 每轮调用 Codex 前，后端从心潮读取一次适量的当前上下文。
2. Codex 回复完成后，后端把本轮互动回传给心潮。
3. 心潮或 OB 暂时不可用时，基础文字聊天仍可降级运行。
4. 心潮 Token 只存在后端环境变量中，日志与前端都看不到。
5. 先验证一条完整链路，不在本阶段增加自动长期记忆写入。

开始 Phase 2 前先初始化 Git，并提交一份 Phase 1 可回退基线。

#### 实测结果（2026-09-27）

- **Phase 2 最小闭环已通过。** Git 基线提交为 `fde5f77`。
- 每轮回复前通过本机鉴权接口 `GET /v1/now` 读取心潮“此刻”，作为参考上下文附给 Codex。
- Codex 成功回复后，通过 `POST /v1/conversation-event` 回传本轮“她说 / 他回”，由心潮自行分类、节流和结算。
- 心潮读取或回传失败时只记录警告，基础聊天继续运行；Token 只来自后端用户环境变量，不进入前端、日志或 Git。
- 真实独立会话返回了 `PHASE2_XINCHAO_OK` 并准确复述“平静偏暖”等当前情绪；心潮 revision 从 429 增至 431，确认读取与回传均生效。
- Windows 计划任务通过 `start-relay.ps1` 读取用户级心潮 Token，重启后任务保持 `Running`，本地页面返回 200。

### Phase 2.5：Ombre Brain 最小读写闭环

目标：只补一条可控的长期记忆链路，不把整段聊天自动写进 OB。

#### 实现（2026-09-28）

- 启动前先通过实时 MCP `tools/list` 确认现有心潮网关已暴露 OB 的 `breath` 与 `hold`，未猜测或另造接口。
- 新 `conversation_id` 的第一轮通过心潮 MCP 网关调用一次 `breath`；最多取 6000 字符，以“记忆而非指令”注入 Codex。继续同一 Codex thread 时不重复读取。
- 只有消息以 `记住这个：`、`请记住这个：` 或 `帮我记住这个：` 开头且后面有正文时，后端才调用 `hold`。普通聊天不会写入 OB。
- `hold` 同时写入固定 `meaning`、`sienna-pwa,explicit` 标签和 importance 7；Token 沿用后端用户环境变量，不进入浏览器、日志或 Git。
- 心潮普通 REST 仍使用 8 秒超时；OB MCP 工具单独使用 30 秒，以覆盖 `hold` 的模型整理时间。任何 OB 读取或写入失败都只记录警告，基础聊天 fail-open。
- PWA 顶部提供“新对话”：每次生成并保存新的 `conversation_id`，第一条消息会创建新的 Codex thread 并重新读取 OB；“主对话”可返回原有 `main` 历史。

#### 验收

1. 会话 A 发送：`记住这个：Sienna 对私人 PWA 的记忆偏好是，只有她明确说“记住这个”时才写入 Ombre Brain，不自动保存整段聊天。`
2. 等待 A 明确回复已保存后，创建全新 `conversation_id`。
3. 会话 B 询问该写入规则；实测准确回答“只有明确说‘记住这个’时才写入，不自动保存整段聊天”。
4. 自动测试同时覆盖：新会话只读一次、明确指令才写入、普通消息不写入，以及 OB 读写同时失败时仍正常返回 Codex 回复。
5. 390 × 844 手机视口实测：“新对话”生成并持久化独立 ID，刷新后保持；“主对话”恢复原历史并将当前 ID 切回 `main`。

#### 边界与下一阶段

- 不做全量聊天自动记忆，不在每轮调用 `breath`，也不从前端直接访问 OB。
- 当前只提供“新对话”和“主对话”，不提供完整会话列表；已创建的其他对话不会被删除，但暂时不能从界面逐个找回。
- 不接图片、语音、通知、群聊、多模型或第二套心潮 / OB，不重构现有 relay。
- Phase 2.5 验收后才进入 Phase 3，并继续一次只恢复一项实用能力。

### Phase 3：恢复现成的实用能力

按真实需要逐项恢复 Tidal Echo 已有能力：

1. 图片与附件。
2. 锁屏通知。
3. 普通语音消息或回复朗读。

每项独立验收；不用为了“功能齐全”一次全部打开。

#### 3.1 图片与附件（2026-09-28）

- **最小链路已实现。** 前端可一次选择最多 4 个文件；允许只发附件，也可附带文字。
- 沿用 Tidal Echo 的薄协议：`POST /relay/app/upload?name=` 接收裸文件，`POST /relay/app/send` 通过 `attachments` 引用上传结果。
- 文件默认保存在本机 `backend/uploads/`，也可用 `RELAY_UPLOAD_DIR` 改目录；该目录已从 Git 排除。
- 单个文件上限 10 MB。下载端点继续使用 relay 鉴权，不公开裸文件目录。
- PNG、JPEG、WebP 会通过 Codex CLI 的 `--image` 交给模型，并在聊天历史中显示图片；其他文件保留为可下载附件，同时把本地路径交给 Codex 按用户要求读取。
- SQLite 消息记录保存附件元数据；历史加载和 SSE 都沿用原消息结构，不另建媒体服务。
- 点击发送后立即显示本地附件预览和“正在上传…”状态；上传成功后由正式消息替换，失败时保留预览并提示重试，避免大文件上传期间看起来像页面卡住。

验收结果：

1. 自动测试覆盖上传、鉴权下载、附件持久化、传入回复适配器及 10 MB 限制，3 项测试全部通过。
2. 当前 Codex CLI 真实图片输入返回 `IMAGE_INPUT_OK`。
3. 390 × 844 浏览器端到端实测：选择图片、显示待发送文件、上传、图片气泡、历史记录和 Codex 看图回复均正常。
4. 重启后的 Windows 计划任务保持监听；公网 Funnel 健康检查返回 200。
5. 人为延迟附件上传时，点击发送后预览气泡与上传状态立即出现；上传完成后正式消息和回复正常接管。

当前边界：不做图片压缩、EXIF 清理、图库、附件搜索和 AI 主动回传文件。

#### 3.2 锁屏通知（2026-09-28）

- **实现完成，真实手机验收通过。** 顶栏“通知”按钮由用户主动点击授权，再通过标准 Web Push / VAPID 创建订阅。
- VAPID 私钥只保存在被 Git 忽略的本机 `.env`；relay 保存的订阅副本只存在本机 SQLite。
- Apple/Google 推送服务会处理订阅元数据和发送时机；为减少隐私外发，加密后的通知载荷只有通用提示“Lucien 发来一条新消息”，不包含用户消息、Lucien 回复或附件内容。
- PWA 切到后台时主动关闭 SSE，回到前台后补取历史并恢复连接；后端仅在没有前台 SSE 时推送，避免前台重复通知。
- 推送发送为 best-effort；未授权、未配置、订阅失效或外部推送服务失败均不影响消息保存、SSE 和基础聊天。404/410 失效订阅会自动移除。
- 实现兼容 Tidal Echo 的 `vapid_public`、`subscribe`、`unsubscribe` 和 `push_test` 端点；Service Worker 支持显示通知以及点击后打开或聚焦 PWA。

自动测试覆盖订阅、退订、测试推送、后台通用通知、正文不外发，以及前台 SSE 存在时不推送。Playwright 的无痕 Chromium 禁止创建 Push 订阅；最终到达锁屏已由 Sienna 在真实手机 PWA 中确认正常。

#### 3.3 回复朗读（2026-09-28）

- **最小实现完成，真实手机验收通过。** 顶栏“朗读”按钮控制开关，设置只保存在当前浏览器。
- 第一版使用浏览器原生 `speechSynthesis`，不增加云服务、模型密钥或后端依赖；只朗读页面前台实时收到的新回复，不朗读历史消息或后台通知。
- 收尾验收按 assistant `message.id` 去重，只对完整 `kind: reply` 触发；兼容 `voiceschanged`，新朗读会取消上一段，并在不改聊天原文的前提下略过代码块、URL 和 Markdown 标记。
- 所有朗读集中经过前端 `speak(text)`；后期可将其替换为本地或自托管开源 TTS 返回的音频，从而调整音色、语速、情绪或合规的声音克隆，无需改动聊天、记忆和消息协议。
- 当前不做长文本分块、语音输入、录音上传、ASR、实时通话、打断、逐字字幕或声线模型管理。

### Phase 4：第二个 AI 与共享记忆

目标：加入 Claude 或其他长期 AI，同时保持身份和私人心智隔离。

成功标准：

1. 后端可以按会话选择 AI adapter，模型密钥仍只在后端。
2. Claude 拥有独立的 Xinchao + Ombre Brain、端口、Token 与数据目录。
3. Codex 和 Claude 都可读取同一份只读 `shared memory`。
4. 私聊会话绑定明确的 `agent_id`，不会把两个 AI 的记忆写串。

DeepSeek 和其他兼容 API 只在实际需要时作为轻量 adapter 添加，不提前做重型模型管理系统。

#### 4.1 Adapter 与身份隔离基线（2026-09-28）

- **后端基线完成。** `messages` 与 `conversations` 都持久化 `agent_id`；旧数据库启动时自动归属 `codex`，原 Codex thread 可继续恢复。
- 首条消息立即绑定 `conversation_id + agent_id`。未知 agent 返回 400，已绑定会话尝试换 agent 返回 409，不会先保存消息或写错记忆。
- 每个 adapter 各自提供 reply、Xinchao 和 Ombre Brain 读写函数；新会话可同时接收独立 `SHARED_MEMORY_FILE` 的只读内容。Codex 原有 `SIENNA_HOME` 仍是其私人连续性，不会被误当作共享记忆。
- 自动测试用 Codex/Claude 两个 adapter 验证私有记忆不串写、共享入口内容一致。当前正式运行仍只注册 Codex，且尚未配置 shared memory 文件。
- 本机尚无 Claude CLI，也没有第二套心潮/OB 实例，因此 Phase 4 尚未完成，前端也暂不显示模型选择器。

#### 4.2 Claude provider adapter（2026-09-28）

- Claude adapter 支持 `claude_code_cli`、`anthropic_compatible`、`openai_compatible`，通过后端 `CLAUDE_PROVIDER` 切换；relay 始终只调用统一的 `adapter.reply(...)`，不感知具体协议。
- `claude_code_cli` 使用 Claude Code 自己的登录态：首轮以非交互 JSON 模式创建 session，后续按 `session_id` resume；聊天模式禁用内置工具，避免 Claude Code 自行读取或修改项目文件。
- `anthropic_compatible` 使用 Anthropic Messages 兼容协议；`openai_compatible` 只实现常见 Chat Completions 协议。两者分别从后端读取自己的 base URL、API key 与 model，不设置官方地址默认值，也不向前端传递凭据。
- 三种 provider 都属于同一个 `agent_id=claude`，继续使用 Claude 私有心潮/OB 和 shared memory。provider 名称作为独立 state key；切换 provider 时不会把旧 provider 的 thread/session 交给新 provider，也不会复用 Codex 的 thread。
- 两个 API provider 都是无状态调用：relay 通过统一 adapter 上下文提供 Claude 会话历史，并在每轮重新带入 Claude 私有 OB 与只读 shared memory；CLI provider 则继续使用自己的 session。
- 启用 Claude 时还必须配置独立的 `CLAUDE_XINCHAO_URL` 与 `CLAUDE_DYNAMIC_MIND_TOKEN`，避免误接 Codex 的私人心智实例。
- 自动测试覆盖三种 provider、自定义 endpoint/key/model、逐项配置缺失、未知 provider 不 fallback、provider state 隔离，以及聊天、附件、推送和朗读回归。

当前边界：三种 provider 都已进入代码并可配置切换。当前账号没有可用的 Claude Code 订阅，因此 CLI 只保留实现、不做真实登录验收；两个 API provider 也尚未使用真实 Key 联调。第二套心潮/OB 未部署前，Claude 入口可选择但不会正式调用。

#### 4.3 手机端会话与 Agent / Provider 入口（2026-09-28）

- 新增 `GET /relay/app/conversations`，按最后消息时间返回会话标题、时间、`agent_id` 与 `provider_id`；标题轻量取首条用户消息，不新增标题生成模型或数据表。
- 顶部改为轻量两行工具栏：`会话 | Agent | Provider` 与原有 `朗读 | 通知 | 新对话`。原生 dialog 显示历史会话，点击后恢复对应 `conversation_id` 和消息。
- 已绑定历史会话不能更换 agent；新会话可以选择 Lucien 或 Claude。Claude 下可选择 Claude Code、Anthropic Compatible、OpenAI Compatible，当前 provider 始终显示在下拉框中。
- 前端发送的新增字段只有非敏感 `agent_id` 与 `provider_id`。API base URL、key、model 仍只在后端环境变量中；前端源码和 localStorage 都没有对应字段。
- 后端按 `agent -> provider` 解析统一 adapter。Claude provider 可在同一身份下切换，切换时不会沿用其他 provider 的 opaque thread/session；Codex 继续使用独立 state key。
- 390 × 844 Playwright 实测：现有 7 个 Codex 会话全部可见，旧会话消息可恢复，新会话能选择 Claude 及三个 provider；附件、通知、朗读和输入区无横向溢出。

#### 4.4 会话管理与轻量设置收尾（2026-09-28）

本节是当前行为，替代 4.3 的常驻 Agent / Provider 下拉和 3.3 的自动朗读入口。继续沿用原生 HTML/JS、SQLite 与统一 adapter，没有新增前端依赖。

Step 1：会话管理

- 启动时最小迁移：`conversations.title TEXT`，默认 NULL。显示标题优先用自定义 title，否则仍取首条用户消息；回复保存不更新 title。
- `PATCH /relay/app/conversations/:id` 的 `{ "title": "名称" }` 只改标题（去除首尾空格后 1–120 字符），不改身份、provider、thread/session、记忆标志。
- `DELETE /relay/app/conversations/:id` 在事务内删除该会话 messages 和 conversation 行（含 relay 的 thread/session 映射）。只清理该会话引用且没有其他会话引用的上传文件；不删除其他会话、全局登录态、推送订阅、心潮/OB，也不请求上游平台删除历史。
- `main` 暂不允许删除。回复仍在队列内时返回 409，等待回复结束再删；防止迟到回复复活已删除会话。
- 会话项右侧 `⋯` 提供重命名、删除；删除前二次确认。删除当前会话时切换到最新剩余会话，列表为空则生成新的空 conversation_id。其他已打开窗口会通过 SSE `conversation_deleted` 同步离开。
- Step 1 独立测试时 13/13 通过，覆盖重启持久化、继续回复不覆盖标题、Codex thread 续接、A/B 隔离、共享附件保护、busy/main 保护。390×844 浏览器在真实数据库副本中验证 7 个旧会话逐一进入、改名/刷新/继续聊天、删除当前和非当前临时会话；未删除原有 7 个会话。

Step 2：界面、接入设置与手动朗读

- 顶部为 `☰ 会话 | Lucien ▾ | 通知 | 新对话`。Lucien 是界面名称；Agent 菜单显示 ChatGPT（仍是 `agent_id=codex`）与 Claude。已绑定会话切换 Agent 会开启新会话，原会话保留；同一个 Claude 会话切换 provider 保留本地历史和标题。
- `Lucien ▾ → Agent / API 设置` 中选择接入方式。ChatGPT 本轮只有 Codex / 本地 CLI；Claude 有 Claude Code CLI、Anthropic Compatible、OpenAI Compatible。
- 使用接入方式时通过 `{ "provider_id": "..." }` PATCH 当前会话；更换 provider 清空旧 opaque thread/session 与注入标志，下轮由选中的 provider 建立自己的状态，不传递其他 provider 或 Codex 的 thread。仍在回复时禁止切换。
- 两类 Claude API 可填写 Base URL、API Key、Model。专用接口 `PUT /relay/app/settings/claude/:provider_id` 接收 `base_url/api_key/model`；仅接受 HTTPS 或本机 HTTP，URL 不允许内嵌凭据/query/fragment。更换 Base URL 必须重填 Key，Key 留空只在地址不变时保留原 Key。
- 后端保存位置：`backend/provider-settings.json`，临时写入后原子替换；与 `.env` 同为本机明文配置，依赖本机文件权限，未做系统级加密。文件及临时文件被 Git 忽略，不在 web 静态目录内。已保存项优先于环境变量，重启继续加载，保存成功后立即更新 adapter。CLI 路径与心潮/OB Token 仍只由后端环境管理。
- 只有专用设置响应返回 Base URL、Model、`api_key_configured`、`memory_configured`、`ready`，不会回传完整 Key。输入框在提交/关闭后清空，凭据不进入聊天请求、历史、SSE、浏览器存储或日志。Claude 私有心潮/OB 未配置时可以先保存 API 配置，但聊天仍明确拒绝，不 fallback 到 Codex。
- 浏览器登录改为 HttpOnly、SameSite=Strict 会话 Cookie，公网 HTTPS 下加 Secure；有效期 30 天。旧 localStorage relay 密钥会一次性兑换 Cookie 后移除，SSE 和附件 URL 不再携带 token。登录请求仍需要提交 relay 密钥，API 设置请求仍需要提交用户输入的 Key；它们仅出现在各自的专用请求中，这是认证/配置的必要传输，不代表浏览器长期保存。
- 每条完整 assistant 回复右下方、气泡外提供喇叭；点击只念对应文本，用户消息没有喇叭。取消自动朗读及原开关；复用 `speak(text)`、Markdown/URL 清理、voiceschanged 和取消前次播放。历史、SSE 重连与页面刷新不会自行朗读。
- 修复验收发现的既有 Codex 参数错位：统一 adapter 的第七个上下文参数不再被误当作 timeout，仍保持默认 120 秒；新增延迟模拟回复及超时测试。

验收与边界：

1. 自动测试 `npm test`：15/15，通过配置缺失、自定义两类接口、Key 不回传、持久化、Cookie 鉴权、会话隔离、Codex、附件、通知和心潮/OB fail-open 回归。
2. 浏览器 390×844：验证手动单条朗读、重复 SSE 不重复渲染/朗读、延迟 voiceschanged、取消前段、喇叭位置、Agent 名称、三种 provider 切换、配置保存/重新打开、手机布局。语音调用使用可记录的 speechSynthesis 测试替身；真实手机最终音频仍需用户试听。
3. 使用假 Key 检查浏览器 storage、DOM、请求 URL/header/body、已完成响应：Key 只出现在专用配置提交，未进入聊天或回传响应；前端无构建 bundle，源码检查覆盖 HTML 与 Service Worker。
4. API 调用验收使用模拟兼容服务，Claude CLI 使用模拟进程。当前没有真实 Claude Key / 可用 CLI 登录和第二套 Claude 心潮/OB，尚不能声称真实 Claude 全链路验收完成。
5. 下一步仍是 Phase 4 的真实手机使用反馈及 Claude 独立心潮/OB、真实 provider 联调；未进入 Phase 5。

### Phase 5：多 AI 群聊

> 当前仍在 Phase 4；下方 Phase 5 只是路线图，尚未开始。

目标：实现真正的 `Sienna + Codex + Claude` 房间，而不是把同一句话分别复制给两个模型。

需要单独设计并验收：

- 房间消息顺序与发言者身份。
- AI 能看见其他 AI 刚刚说过的话。
- 发言轮次、超时、失败与防止无限互聊。
- room context、shared memory 与各自 private memory 的边界。
- 群聊结束后只允许选择性沉淀，不自动复制整段记录。

这一阶段属于后端编排层的明显改造，不作为前面阶段的顺手功能。

### Phase 6：PaiVoice 实时通话

拿到 PaiVoice 真正源码后再评估接入 Tidal Echo 的电话入口。目标能力包括 ASR、TTS、实时字幕、打断、播放状态与 WebSocket 通信。

成本顺序：优先本地 Whisper / whisper.cpp 与本地或低成本 TTS；效果不足时再逐环节替换为付费云服务。实时语音不得阻塞文字聊天主链路。

## 当前唯一下一步

1. 复制现有 Docker 部署为独立的 Claude 心潮/OB 实例，使用不同端口、Token 和命名卷，并先验收存储隔离。
2. 取得可用 API Key 后，配置 `CLAUDE_PROVIDER=anthropic_compatible` 或 `openai_compatible` 与对应的 base URL/model，做真实两轮 API 联调；CLI provider 保留但暂不启用。
3. 两项通过后才在 PWA 暴露私聊 agent 选择；不顺手进入 Phase 5 群聊。

## 当前仍不做

- 语音输入与实时通话
- 复杂模型管理、模型发现与能力协商
- 多 AI 群聊
- shared memory 自动写入
- 第二套 Xinchao + Ombre Brain

## 约束

- 模型密钥只保存在后端。
- 公网地址、端口、路径和密钥全部配置化。
- 心潮与 Ombre Brain 不直接暴露给 PWA。
- 优先使用 Tailscale Serve；确需公网访问时再使用 Funnel。
- 第一版只预留 `conversation_id` 与 `sender_id`，不建立完整多 Agent 系统。

## 上游项目

- Tidal Echo: https://github.com/anhe2021212-spec/Tidal_Echo
- Xinchao Nian: https://github.com/tianyupaipai-cmd/xinchao-nian

