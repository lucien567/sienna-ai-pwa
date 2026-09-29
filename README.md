# Sienna AI PWA

Sienna 与 Lucien 的私人 AI 小家：手机优先、后端自托管，长期保持同一个身份与记忆连续性，并逐步支持切换模型通道。基于 Tidal Echo 的现有聊天链路继续建设，不重做已稳定的功能。

**技术藏在墙后面，用户看到的是家。**

产品方向更新：2026-09-29（Asia/Shanghai）。下文明确区分当前实现、历史记录与长期目标。

## 当前已完成与尚未完成

- Windows 本地 relay、SQLite、手机 PWA、HTTPS / Funnel 与 SSE 已打通，已配置 Windows 用户登录后自动启动。
- Codex CLI 已真实验证两轮聊天与 thread 续接；本地保存 conversation、title、messages 和当前 provider 的运行状态绑定。SSE 当前传送完整回复，不是逐 token 输出。
- 已接入 Lucien 的 Obsidian 连续性、Xinchao 读取与互动回传、Ombre Brain 精简读取及显式“记住这个”写入；心潮 / OB 故障时基础聊天 fail-open。
- 已有历史会话列表、重新进入、新对话、重命名、删除，以及图片 / 附件、通知、每条完整 AI 消息手动朗读。
- Claude adapter 已实现 `claude_code_cli`、`anthropic_compatible`、`openai_compatible`；已有轻量设置入口和后端配置保存，但真实 Claude CLI / API 全链路尚未验收。
- 已有 HttpOnly / SameSite Cookie、HTTPS 下 Secure、设置响应不回传完整 Key、凭据不进入聊天历史 / SSE / 浏览器存储等保护。
- Phase 4.x 已完成 Lucien 身份 / 记忆 / 模型通道最小兼容：同一 conversation 可在四条现有通道间切换，本地历史保留，旧 opaque state 放弃，新通道从 canonical history 与 Lucien 记忆重建上下文。
- 最近自动化验收为 2026-09-29 的 `npm test` 16/16；历史记录里的“7 个会话”是当时验收数据，不是产品固定数量，也不是当前数据库数量承诺。

Home Shell 第一版已实现；尚未实现记忆 / 日记页面、连接测试、Gemini 通道、第二个独立 AI 与群聊。Claude Code 与两种 compatible API 仍缺真实登录 / Key 联调；本轮使用模拟 provider 验收跨通道行为。

## 当前架构与过渡边界

当前代码是：

```text
手机聊天 PWA → Windows relay → SQLite（本地 conversation / messages）
                           → legacy agent adapter → model route / provider / runtime
                           → Lucien 共用的 Obsidian / Xinchao / OB
```

- `agent_id=codex/claude` 与 `messages.agent_id` 仍保留，用于旧数据库、旧请求和 adapter 路由兼容；它们不再表示两个产品人格，也不再锁死 conversation。前端只显示 Lucien 与当前模型通道。
- 同一个 conversation 可在 `codex`、`claude_code_cli`、`anthropic_compatible`、`openai_compatible` 间切换，不新建 conversation；保留 title、messages 与附件引用。conversation 的 legacy `agent_id` 随当前 provider 归属更新，历史消息的旧值保持不变。
- 当前每个 conversation 只保存一个活动 provider 的 opaque thread/session 绑定（兼容字段名为 `codex_thread_id`）；切换 provider 会清空旧绑定及记忆注入标志，不是按 provider 永久保留多份可恢复的 session。
- 新 provider 第一次接管时，Codex CLI、Claude Code CLI 和两种 compatible API 都会收到最多 200 条现有本地 canonical history；随后各自只恢复自己的新 opaque session。切回旧 provider 同样创建新 session，不误用另一通道的状态。
- 所有生产 provider 复用当前 Lucien Xinchao / OB；Claude 路径还会读取同一份 Obsidian 连续性。心潮互动使用统一的 Lucien session 标识；不再读取或要求 `CLAUDE_XINCHAO_URL` / `CLAUDE_DYNAMIC_MIND_TOKEN`。
- 旧方案的可选 `SHARED_MEMORY_FILE` 仍是少量共同事实的只读 Markdown 入口，不是 Lucien 完整长期记忆的替代品；不为它另建向量数据库。
- 第二套 Claude 私有心潮 / OB 没有正式部署及真实数据，因此未创建、合并或迁移不存在的数据。

旧“双 AI / Claude 独立身份”产品方案已被下文的新方向替代。没有新增表或执行数据库迁移；保留现有字段和历史数据兼容。

## 产品原则与目标架构

### 一个 Lucien，多条模型通道

```text
Sienna → Sienna × Lucien Home
             → conversation / canonical local history
             → Lucien（同一身份、同一套长期记忆）
             → model route → provider / protocol / runtime
```

- 当前主身份只有 Lucien。Codex CLI、Claude Code CLI、Anthropic Compatible、OpenAI Compatible，以及未来 Gemini / 本地模型，首先是 Lucien 的不同通道，不默认是不同的人。
- 身份、persona、Obsidian 连续性、Xinchao 与 OB 长期记忆属于 Lucien，不属于某一家 API。Lucien 的各通道应复用同一套记忆；保留明确指令才写 OB 和故障 fail-open 的边界。
- `model route` 是用户选择的接入配置，`provider` 只负责具体调用和自身运行状态。上层聊天保持薄 adapter 边界，不引入复杂模型注册、发现、能力协商或多 Agent 框架。
- 后续通道可描述 `display_name`、`provider`、`model`、按需使用的 `base_url` / `api_key`；当前仍是固定 provider 配置，不宣称已有任意多通道目录。
- 现有 `agent_id=codex/claude` 暂留兼容，前端后续逐步隐藏其“不同人格”的语义。未来真正增加独立 AI 时，再明确身份字段与通道字段的职责，不做破坏性迁移。

### 同一 conversation 切换通道的规则

本地 conversation 与 canonical message history 是主记录，上游 session 不是唯一历史来源。当前最小实现遵守：

1. 切换前后保留同一个 `conversation_id`、title、全部本地消息与附件引用。
2. 清除或放弃旧 provider 的 opaque thread/session 绑定；切回旧 provider 也不要求恢复先前绑定。
3. 新 provider 建立自己的运行 session；无状态 API 则构建独立请求，不伪造必须持久化的上游 session。
4. 需要上下文时，从本地 canonical conversation history 加 Lucien 共用记忆重新构建。不得把其他 provider 的 thread/session 交给新 provider resume，也不能只换名字却丢掉上下文。
5. Codex、Claude Code、Anthropic Compatible、OpenAI Compatible 的 thread/session/request state 严格隔离；统一身份不等于混用运行状态。

以上契约已通过 mock provider 自动化与浏览器验收；没有真实 Claude 登录或 API Key，因此只说明路由、历史、记忆装配和状态隔离正确，不声称真实 Claude 服务已联调。

### 安全与数据边界

- 模型调用、已保存 API Key 的读取和持久化只在后端。设置 GET 只返回 configured / masked 状态，绝不返回原 Key。
- 用户可在专用设置表单输入新 Key，并通过鉴权的专用配置请求提交；提交 / 关闭后清空，不在前端长期保留。Key 不进入 localStorage / sessionStorage、普通聊天请求、历史、SSE、URL、日志或错误回显。
- Base URL / Model 不是秘密凭据，可在设置页显示；不得把 API 地址写死为官方地址。保留现有 URL 校验，以及“同地址空 Key 保留旧值、更换地址必须重填 Key”的保护。
- 现有配置仍在本机明文文件中，依赖文件权限且被 Git 忽略；不宣称已有系统级加密。公网访问继续鉴权，心潮 / OB 不直接暴露给 PWA。
- 未来连接测试不得创建聊天记录、thread/session 或写入记忆；当前没有此功能。
- 不把整段聊天自动写进长期记忆，也不把潜在旧 Claude 私有记忆直接当成 Lucien 的记忆。若核实存在独立数据，另行确认处理方案；若不存在，不做迁移。

### Home Shell：第一版已完成

当前使用同页 hash route：`#/home`、`#/chat`、`#/settings`。登录后默认进入 Home；聊天是 Home 下的子页面，技术配置进入 Settings。Chat DOM 始终保持挂载，页面切换只改变可见状态，因此 SSE、输入草稿、附件选择、滚动位置和当前 conversation 不会因回家而重新初始化。

- 首页像客厅 / 玄关，使用客户端本地日期、时间和简单时段问候，Lucien 是唯一核心入口。
- 温暖、私人、安静、融合，技术配置尽量放在设置页；不用仿手机操作系统、密集 App Grid、工具控制台、强科技感、霓虹或仪表盘视觉。
- 保留现有会话、消息、附件、通知、手动朗读和安全能力；继续关注手机键盘、safe-area、动态视口与 PWA 全屏体验。
- 记忆、日记、第二 AI 和群聊仍未实现，因此 Home 第一版不显示这些入口，也没有空白占位页。
- 前端仍为原生 HTML / CSS / JavaScript；CSS 与 JS 已从 `web/index.html` 拆到 `web/app.css` 和 `web/app.js`。Service Worker `sienna-ai-v12` 缓存带版本号的静态文件，避免旧 worker 继续返回拆分前缓存。

## 近期路线与验收顺序

1. **Phase 4.x 文档定版（已完成）**：重整 README，保留完成事实和历史验收，明确新旧方案关系。
2. **Phase 4.x 最小兼容调整（已完成）**：统一 Lucien 身份 / 记忆与 model route / provider 的职责，保留旧字段兼容，不为第二 AI 新建服务。
3. **Phase 4.x 跨 provider 自动化与浏览器验收（已完成）**：同一 conversation 往返切换，保留标题、消息、附件与历史入口；旧 opaque 状态不传递，新通道收到本地历史和 Lucien 记忆。真实 Claude 服务联调仍待有可用登录 / Key 时单独完成。
4. **Phase 5 Home Shell 第一版（已完成）**：建立 Home / Chat / Settings 页面与 hash 导航，复用现有聊天和设置，保持 Chat DOM 常驻；记忆 / 日记功能仍需单独确认范围。
5. **后续按需增强**：继续真实模型通道联调与体验完善，再逐项评估语音、记忆和生活化能力；不一次性搬入所有功能。

旧 Phase 5“多 AI 群聊”和 Phase 6“PaiVoice 实时通话”不再是强制顺序；移入下面的可选长期方向。

## 第二 AI 与群聊：延后，但保留扩展位

可选顺序：用户决定试住（可先一个月）→ 第二 AI 独立私聊验收 → 有长期价值再保留 → 三人群聊。不合适可撤掉，不影响 Lucien 主线。现在不购买第二份长期订阅、不部署第二 AI，也不实现群聊。

未来第二 AI 必须有独立名字、persona、长期记忆、provider 配置与 session/request state，以及独立私聊；若采用心潮 / OB，也应有自己的实例与私人记忆边界。它不是“Claude 版 Lucien”，不因底层 provider 与 Lucien 相同就复用配置绑定、会话状态或私人记忆。

群聊目标仍为 **`Sienna + Lucien + 第二个独立 AI`**，不是多个 Lucien 模型互聊。参考 AionsHome 的设计方向：

- `room / participant / sender`：独立房间、参与者、明确发言者和共同时间线。
- `reply_order`：Lucien 优先、第二 AI 优先、随机或手动；可手动点名回复。
- `ai_chat_rounds`：限制 AI 互聊回合，避免无限互聊；一方失败 / 超时不应拖垮另一方本轮回复。
- room context 可共享，私人记忆隔离；群聊全文不得无条件自动写进任何一方私人记忆，只允许经明确规则选择性沉淀。

当前“预留”仅指记录这些边界、保留已有 `conversation_id` / `sender_id` 及未来按 actor 隔离的扩展空间；本轮不新增表、字段、空 API、群聊调度器或多 Agent 框架。未来再按实际需要设计 room 与私聊的关系。

## 长期灵感池（不是开发承诺）

高质量本地 / 自托管 TTS 与可调音色、实时语音、图片生成、记忆查看 / 编辑、日记、小剧场、MCP 工具、Android 原生壳、位置 / 日程等生活能力，均按实际需要单独评估。

原 PaiVoice 实时通话设想仍可在取得源码后评估：ASR、TTS、字幕、打断、播放状态与 WebSocket；优先本地 Whisper / whisper.cpp 和本地或低成本 TTS，再按效果决定付费服务。语音不得阻塞文字聊天。第二 AI 与群聊按上一节的启用条件推进，不因为进入灵感池就启动开发。

## Phase 0–4 实现与验收记录

以下保留各阶段当时的目标、实现和测试证据，不代表所有旧目标仍生效。除 4.5 明确列出的本轮测试外，早期验收未在本轮逐项重做。旧双 AI 身份方案已被新版产品方向替代；3.3 的自动朗读和 4.3 的旧界面已由 4.4 替代。历史版本号、耗时、会话数量和部署状态都以记录日期为准。当前能力看本文前部，后续顺序以“近期路线与验收顺序”为准。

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

> 旧方案历史记录：本节原目标已由“Lucien 单一身份、多模型通道”替代，不再要求先部署 Claude 独立心潮 / OB。下面保留已实现的 adapter、状态隔离与验收事实；身份 / 记忆路由兼容已在 4.5 完成。4.1 的“前端暂不显示”是当时状态，入口已在 4.3 / 4.4 完成。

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

本节记录当前代码行为，替代 4.3 的常驻 Agent / Provider 下拉和 3.3 的自动朗读入口；其中旧 Claude 身份 / 私有记忆要求不是新产品目标。继续沿用原生 HTML/JS、SQLite 与统一 adapter，没有新增前端依赖。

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
5. 当时尚未进入 Phase 5。原计划继续部署 Claude 独立心潮/OB 的步骤现已被新版方向替代；手机反馈和真实 provider 联调仍需按新路线完成，不将模拟验收当成真实上线。

#### 4.5 Lucien 身份 / 记忆 / 模型通道最小兼容（2026-09-29）

- 将 Codex 与三种 Claude adapter 的 system identity 统一为 Lucien；Claude adapter 的消息 sender 也改为 `lucien`。旧 `agent_id` 字段继续保存 route family 兼容值，不作为人格或 conversation 锁。
- provider 选择改为跨 legacy agent 的全局路由。同一 conversation 切换时同时更新当前兼容 `agent_id/provider_id`，清空单个 `codex_thread_id` 与 `memory_loaded`；不删除 title、messages 或附件，不新增状态表。
- Codex / Claude Code 新建运行 session 时，把切换前最多 200 条本地消息格式化为 Sienna / Lucien canonical transcript；两种 compatible API 继续用同一份本地 history 构造请求。任何通道都不 resume 其他 provider 的 opaque state。
- 三种 Claude 路径不再要求第二套心潮 / OB，改用现有 Lucien Xinchao / OB，并在首次接管时读取同一 `SIENNA_HOME`。`.env.example` 删除未部署的第二套记忆配置；API Key 保存、遮蔽和专用请求边界不变。
- UI 删除 ChatGPT / Claude 人格选择，改成一个“Lucien 模型通道”列表。已绑定 conversation 切换通道时原地 PATCH，顶部和会话列表显示当前通道名称，不自动新建 conversation。

验收：`npm test` 16/16。覆盖旧 conversation 读取与切换、Codex → Anthropic Compatible → OpenAI Compatible → Codex、同 provider resume、跨 provider thread 为 null、canonical history 逐段增长、共用 Lucien 记忆、重命名 / 删除、附件 / SSE / Push / 手动朗读及 API Key 安全回归。隔离 mock relay 的 390 × 844 浏览器实测保留同一旧会话历史，并在原会话切换至 OpenAI Compatible 后得到新通道回复。没有真实 Claude 登录 / API Key，本节不声称上游服务已真实联调。

边界与后续验证备忘：

- 当前跨 provider 接管 conversation 时，canonical local history 最多注入 200 条。这只是当前上下文重建策略，不代表 Lucien 的长期记忆容量。若未来长会话连续性出现明显下降，再考虑升级为“近期原文 + 更早历史摘要 + Lucien 长期记忆”的分层上下文；本阶段不实现摘要或新的记忆系统。
- 当前 Claude 路径仅通过模拟 provider 完成自动化验证，尚未使用真实 Claude Code 登录或真实 Anthropic / OpenAI-compatible API Key 做端到端验收。未来具备真实凭据后，需要补做 real E2E，并确认 session 隔离、history 重建、Xinchao / OB 共用与错误处理均正常；本阶段不购买、配置或联调真实凭据。

## 当前仍不做

- 为 Lucien 的不同模型通道建立不同人格或第二套记忆
- 语音输入与实时通话
- 复杂模型管理、模型发现与能力协商
- 第二 AI、长期订阅采购与多 AI 群聊实现（保留未来扩展位）
- shared memory 自动写入
- 第二套 Xinchao + Ombre Brain

## 开发、验证与交接

- 运行环境：Node.js >= 24；本机配置沿用 `.env.example`、`.env` 和后端 provider 设置。不要提交真实密钥、数据库或上传文件。
- 启动命令为 `npm start`；自动化测试为 `npm test`。涉及 UI 时另做手机尺寸浏览器验证；真实通知到达、实际语音和真实 provider 调用应分别注明是否验证。
- 文档修改核对 `git diff --check` 和改动文件范围，不把历史测试成绩写成本轮结果。后续代码修改必须跑相关测试及必要回归，报告未验证项。
- Codex 与 Claude Code 可以轮流开发同一 Git 项目；开发工具不等于产品里的第二个聊天身份。每轮限定范围、完成验证、形成提交后再交接，不让两个 coding agent 在同一目录无序同时修改。
- 交接时阅读 README 与 Git 历史，区分当前实现、目标设计、历史验收和待办；保留用户已有改动，不因换开发工具推翻架构。
- 继续保持轻量原生前端和薄 relay / adapter；后端当前在 Windows，需要 24 小时在线时再评估 VPS，不预先改变前端协议。公网地址、端口和服务路径由配置管理；不扩大心潮 / OB 暴露范围。
- 网络部署优先使用 Tailscale Serve，确需公网访问时使用 Funnel 并保留 relay 鉴权；现有手机无 Tailscale 客户端的访问方案不因文档更新而变更。

Home Shell 第一版完成后停下汇报；记忆、日记、第二 AI、群聊和语音仍需用户单独确认再开始。

## 参考项目与借鉴边界

- [Tidal Echo](https://github.com/anhe2021212-spec/Tidal_Echo)：现有 PWA、relay 协议和聊天链路的基础。
- [Xinchao Nian](https://github.com/tianyupaipai-cmd/xinchao-nian) 与现有 Ombre Brain：动态状态、互动回传和长期记忆；继续以实际部署接口为准，不猜测接口。
- [AionsHome](https://github.com/death34018-hue/AionsHome)：用户指定的 Home Shell、页面分层、移动端组织、模型通道和群聊编排参考；只借结构和导航思路，不照搬工程、仿手机 OS / 工具控制台视觉，也不复制任何回传完整 API Key 的做法。

后续按需核对 AionsHome 的参考入口（来自产品说明，本轮未拉取或审查上游代码）：`aion-chat/static/home.html`，`chat.html` / `chat.css`，`chatroom.html` / `chatroom.js`，以及 `aion-chat/chatroom.py`、`aion-chat/routes/chatroom.py`、`aion-chat/config.py`、`aion-chat/routes/settings.py`。实际借用前再确认文件、实现与许可证；若复制或改造实质代码，保留适用的版权和许可声明，不把说明中的许可描述当作已核验事实。

判断新增能力时先问：它是否帮助 Lucien 更连续、更自然、更像家？它属于身份、模型通道还是未来第二 AI？应出现在 Home 还是设置？现在就需要，还是先留在灵感池？

