# Sienna × Lucien Home

Sienna 与 Lucien 的私人 AI 小家。手机优先、本地保存、保持同一个 Lucien 与连续记忆。

**界面和体验属于小家，成熟能力来自 AionsHome 的真实源码迁移。**

当前方向确定于 2026-09-29（Asia/Shanghai）。本仓库是唯一主项目；迁移完成后，旧 AionsHome 本地工作副本已于 2026-10-11 退役。

## 当前状态

当前可用版本已经把入口与鉴权收口到 FastAPI；Tailscale Funnel 提供 HTTPS 公网入口，家门密码保护全部聊天 API：

```text
手机 PWA
  -> Python FastAPI 127.0.0.1:8787（登录、PWA、公开 API、SSE、聊天与数据）
  -> Codex / Claude CLI / Anthropic-compatible / OpenAI-compatible / Web Push
  -> 原有 SQLite + Codex App Server
  -> Lucien 的 Obsidian / Xinchao / Ombre Brain
```

### 恢复工作先看这里

- **当前基线（2026-10-07）**：`main` 最新功能提交为 `76c4868`；Codex 文字与图片聊天、会话/历史、附件、SSE/回复队列、鉴权和 Context Projector V1 均已由 FastAPI 承担。
- **运行入口**：`https://desktop-qlk367t.tailcd0880.ts.net/` → Tailscale Funnel → `127.0.0.1:8787`；手机无需连接 Tailscale，但仍必须通过家门密码鉴权。
- **家门密码**：双击 `change-home-password.cmd` 在本机隐形输入两次；密码不进入聊天或日志，登录 Cookie 有效期一年。
- **自动启动**：Windows 登录任务 `Sienna AI Relay` 运行 `start-relay.ps1`，异常退出后每分钟重试，最多三次；旧 `AionsHome` 任务已删除。FastAPI 是唯一后端进程，监听 `127.0.0.1:8787`。
- **Memory V2 唯一任务清单**：[Memory V2 总任务清单](docs/memory-v2-roadmap.md)；主线先做可靠检索、按话题回忆、日记关联和真实验收，历史全量导入先清点再隔离试验。新想法先入池，不等于启动施工。
- **当前记忆主线**：[Memory Write V1 完整归档](docs/memory-write-v1.md)是技术真相源；支持显式与自主记忆、SQLite evidence、可靠父任务与手动重试，并可让 Writer 跟随实际聊天模型或独立指定四类 Provider。Writer 模型优先从 Codex 本地目录或 compatible `/models` 下拉选择，无发现能力时保留手动输入。
- **当前停点**：心潮网关尚未转发 OB 的 `breath_search(with_ids=True)`，因此写前语义搜索去重仍待接通；不要把直连 OB 服务令牌塞进小家后端绕过边界。
- **运维警告**：心潮当前运行 3.3.9、远端为 4.0.0；OB 实际运行 3.6.14，而本地基础源码/镜像仍为 2.6.5。版本对齐前不要重建 `ombre-brain`。

### 2026-10-20 家门按钮无响应回归

- **现象**：登录页能显示、密码框能输入，但点击“回家”后既不进入小家，也不显示密码错误。
- **原因**：共读 V4 合并时，`web/index.html` 中原有的 Codex 模型设置 DOM 与 `chatModelSettings` 状态被误删，但 `web/app.js` 仍会无条件绑定这些控件。模块在绑定 `#refreshChatModels` 时对 `null` 调用 `addEventListener`，因此在更靠后的登录提交监听器注册前就停止执行。Service Worker 的 v48 缓存继续提供了这份损坏脚本。
- **解决**：恢复被误删的模型设置 DOM 和状态，从 `web/src/` 重新生成 `web/app.js`，并把 PWA 缓存与资源 URL 推进到 v49。修复提交为 `4a82d92`。
- **验证**：原有静态 PWA 测试先稳定复现缺失 DOM；修复后 JavaScript 语法检查、224 项全量测试、真实 Funnel 浏览器按钮反馈均通过。使用本机真实门锁值且不打印密码完成端到端检查：登录返回 200、签发 Session Cookie、带 Cookie 的历史请求返回 200。
- **恢复提示**：已打开旧页面的浏览器先执行一次强制刷新（Windows Chrome/Edge：`Ctrl+Shift+R`）。这个症状属于前端启动失败，不要因此轮换家门密码、重登 Codex 或删除数据库。

已经实现：

- Home / Chat / Settings 三个页面与手机 PWA。
- Codex 真实聊天、会话续接与本地历史。
- 会话列表、新建、重命名、删除。
- 图片与附件、Web Push、单条回复朗读。
- Codex、Claude Code、Anthropic Compatible、OpenAI Compatible 通道路由。
- Lucien 共用的 Obsidian 连续性、Xinchao 与 Ombre Brain。
- HttpOnly Cookie 鉴权与后端保存 API Key。
- 原小家界面已接通 FastAPI 的 Codex 文字与图片聊天；真实界面测试收到“`小家迁移成功`”。
- 会话列表、历史、消息写入、改名、模型状态、删除和附件文件已由 FastAPI 管理；没有复制或重建历史库。
- FastAPI 已负责回复队列、模型路由、忙碌状态、消息顺序、记忆注入、SSE 发布，以及 Codex 文字与图片通道的上下文投影、最终模型输入和模型执行；SQLite 保留完整原始消息。
- Claude CLI、Anthropic-compatible、OpenAI-compatible、provider 设置和 Web Push 均由 FastAPI 直接执行。
- Relay Key 的 HMAC Cookie、跨站写请求保护、全部 `/relay/*` 公共路由和静态 PWA 均由 FastAPI 负责。
- 项目自己的 `.venv`、受鉴权健康检查和一键联合启动。
- 自动化测试以 Python `unittest` 全量结果为准。

仍未完成：

- [Memory Write V1](docs/memory-write-v1.md)：显式/自主记忆、多模型 Writer 与隐私授权已实现。Phase 3 以保守方案收口：经心潮调用 OB `diary_write`，完整 evidence 与日记一致才防重，差异独立新建、不自动语义合并。保留 SQLite ledger 与不确定结果的人工核对边界；OB 升级后须重验专用接口。
- [审计修复阶段 B 设计约束](docs/audit-stage-b-constraints.md)：已确认 Codex 执行超时与多 Provider 真实图片输入的验收边界，当前仅归档设计，不在阶段 A 施工。
- 真实 Claude CLI / API 联调。
- Gemini 通道。
- 记忆与日记页面。
- 语音输入和实时通话。

第二 AI 和群聊不属于当前迁移范围。先把 `Sienna + Lucien` 的单人小家完整做好，最后再单独决定是否需要。

## 已确定的新路线

保留现有小家的界面、产品身份、数据与已经稳定的能力；后端逐步迁移到 Python/FastAPI，使 AionsHome 的模块可以直接采用，而不是继续照着它重新实现。

目标结构：

```text
Sienna × Lucien Home
  -> 现有 Web/PWA
  -> Python FastAPI
  -> 本地 SQLite
  -> 从 AionsHome 迁入的聊天、模型与上下文模块
  -> Lucien 的现有记忆系统
```

后端迁移已完成；不保留第二套 Node 后端。

## 迁移顺序

1. **基线（完成）**：保留当前可运行提交，确认数据、启动项与测试基线。
2. **FastAPI 与真实文字聊天（完成）**：现有小家界面已调用迁入的 Codex App Server 代码。
3. **数据、实时链路与访问入口（完成）**：会话、消息、附件、SSE、回复队列、聊天决策、Relay 鉴权和 PWA 静态服务均由 FastAPI 承担。
4. **上下文与记忆（持续施工）**：Context Projector V1 与 Memory Write V1 已进入 FastAPI；自主候选在聊天空闲 25 秒后静默判断，普通新消息与“别记”会使尚未提交的候选失效。聊天与 Writer 职责独立，模型可相同也可不同。
5. **收尾（完成）**：provider、设置和 Web Push 已迁入 Python；旧 Node 后端已删除。

每一步必须满足：原功能不丢、数据可继续使用、相关测试通过，才删除被替代实现。

### Context Projector V1

- FastAPI 直接执行 Codex、Claude CLI、Anthropic-compatible 和 OpenAI-compatible 通道；路由、队列与记忆决策仍只在 FastAPI。
- 40K 估算 token 触发轮换，保留约 12K 原文 tail；capsule 目标约 1.5K，硬上限 2K。
- 三次成功增量轮换后，下一次从 SQLite 原始历史重建 capsule；原消息和附件元数据始终不删除。
- Obsidian、Ombre Brain、Xinchao 和临时 recall 只在当前轮注入，不进入摘要证据。
- 当前消息的图片作为真实模型输入，较早图片只保留附件记录；更细的图片衰减策略不属于 V1。

## 源码采用规则

- 优先迁入 AionsHome 已有的真实模块；不再仅根据界面或说明重新模仿。
- 只搬当前需要的依赖链，不整仓复制，不预先搬摄像头、音乐、基金、壁纸等未决定功能。
- 迁入的代码记录原文件与来源提交；保留适用的版权和 MIT 许可声明。
- 小家的身份、界面与数据规则优先；AionsHome 中与这些规则冲突的个人配置不直接带入。
- 世界书、上下文压缩和长期记忆先划清职责，重复功能只保留一套。

源码来源：

- 上游：[death34018-hue/AionsHome](https://github.com/death34018-hue/AionsHome)
- 迁移工作副本：原 `D:\Codex\AionsHome` 已在运行时解耦及重启验收后于 2026-10-11 退役；GitHub 上游与 Fork 保留源码历史。
- 当前工作分支：`main`
- 当前 Fork：`https://github.com/lucien567/AionsHome.git`

## 清理规则

项目最终只保留一套正在使用的实现：

- 不建立 `legacy/`、`old/`、`backup/` 目录。
- 不保留 `.bak`、注释掉的大段旧代码、废弃脚本或重复配置。
- 新模块验收通过后，立即删除它所替代的代码和依赖。
- Git 保存历史，仓库内部不另存代码备份。
- 数据库、上传文件、密钥和运行状态必须先确认迁移成功，不能当作旧代码直接删除。
- 清理完成后检查引用、依赖、启动项、空目录和忽略文件。

Codex 聊天已改用标准目录 `C:\Users\33047\.codex` 的认证与模型目录；旧 `C:\Users\33047\AppData\Local\AionsHome\codex-chat` 已于 2026-10-11 删除。

## 开发与验证

当前启动与测试：

```powershell
.\start-relay.ps1
.\.venv\Scripts\python.exe -m unittest discover -s server -p 'test_*.py'
```

真实密钥、数据库、上传文件和本机运行数据不得提交到 Git。

`start-relay.ps1` 直接以前台 FastAPI 启动 `127.0.0.1:8787`。Provider 调用失败或 Push 不可用时，不影响 Codex 聊天、历史、会话、附件和 SSE。

Windows 登录后由计划任务 `Sienna AI Relay` 调用该脚本；任务从任意工作目录启动都必须先切到项目根目录。旧 `AionsHome` 登录任务已在迁移验收后删除，避免两套服务抢占入口。

迁移时每次只完成一个可验证切片：

1. 修改前确认当前测试与运行状态。
2. 迁入最小依赖链。
3. 自动测试后进行手机尺寸浏览器验证。
4. 验证数据与现有功能。
5. 删除被替代实现并再次测试。

## 产品边界

- Lucien 是当前唯一主身份；模型通道不是不同人格。
- 当前产品只有 `Sienna + Lucien` 的单人聊天；不迁入群聊和第二 AI 的代码、配置或依赖。
- 群聊只在单人小家全部完成后重新讨论，不作为当前路线中的待办。
- 文字聊天始终是基础能力；语音、摄像头和其他生活功能按需迁入。

判断一个功能是否进入小家，只问三件事：现在是否需要、AionsHome 是否已有可复用实现、迁入后能否删除一份旧代码。
