# Sienna × Lucien Home

Sienna 与 Lucien 的私人 AI 小家。手机优先、本地保存、保持同一个 Lucien 与连续记忆。

**界面和体验属于小家，成熟能力从 AionsHome 的真实源码逐步迁入。**

当前方向确定于 2026-09-29（Asia/Shanghai）。本仓库是唯一主项目；AionsHome 只在迁移期间作为源码与临时运行来源，不是第二个最终产品。

## 当前状态

当前可用版本已经完成公网入口收口：

```text
手机 PWA
  -> Python FastAPI 127.0.0.1:8787（登录、PWA、公开 API、SSE、聊天与数据）
  -> Node 127.0.0.1:8092（仅执行明确指定的 provider、设置和 Web Push 命令）
  -> 原有 SQLite + Codex App Server
  -> Lucien 的 Obsidian / Xinchao / Ombre Brain
```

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
- 暂留 Node 的非 Codex provider executor 只执行 FastAPI 明确指定的内部任务，不选择 provider、不拼装记忆、不保存消息，也不发布 SSE。
- Relay Key 的 HMAC Cookie、跨站写请求保护、全部 `/relay/*` 公共路由和静态 PWA 均由 FastAPI 负责。
- Node 只监听回环地址；每次启动使用临时生成的 32-byte 内部密钥，密钥不落盘、不打印。
- 项目自己的 `.venv`、受鉴权健康检查和一键联合启动。
- 自动化测试以仓库当前 `npm test` 和 Python `unittest` 全量结果为准。

仍未完成：

- 真实 Claude CLI / API 联调。
- Gemini 通道。
- 记忆与日记页面。
- 语音输入和实时通话。
- 将仍需保留的 provider executor 和 Web Push 执行逐步迁入 Python，最终删除 Node 运行时。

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

迁移期间 Node 与 FastAPI 可以短暂并存；最终不保留两套相同后端。

## 迁移顺序

1. **基线（完成）**：保留当前可运行提交，确认数据、启动项与测试基线。
2. **FastAPI 与真实文字聊天（完成）**：现有小家界面已调用迁入的 Codex App Server 代码。
3. **数据、实时链路与公网入口（完成）**：会话、消息、附件、SSE、回复队列、聊天决策、Relay 鉴权和 PWA 静态服务均已迁入 FastAPI；Node 只保留内部 executor 与 Push。
4. **上下文与记忆（进行中）**：Context Projector V1 已进入 FastAPI；长期记忆仍保持独立，不复制第二套重复世界书。
5. **收尾**：逐项迁走仍在使用的 provider/Push executor 后删除 Node 运行时；不保留第二套公开后端。

每一步必须满足：原功能不丢、数据可继续使用、相关测试通过，才删除被替代实现。

### Context Projector V1

- 接入 FastAPI 直接执行的 Codex 文字与图片通道；其他模型暂由 Node executor 执行，但路由、队列与记忆决策都在 FastAPI。
- 40K 估算 token 触发轮换，保留约 12K 原文 tail；capsule 目标约 1.5K，硬上限 2K。
- 三次成功增量轮换后，下一次从 SQLite 原始历史重建 capsule；原消息和附件元数据始终不删除。
- Obsidian、Ombre Brain、Xinchao 和临时 recall 只在当前轮注入，不进入摘要证据。
- 当前消息的图片作为真实模型输入，较早图片只保留附件记录；更细的图片衰减策略不属于 V1。Node 不包含 token、capsule、cut、summary、rebuild 或 fallback 规则。

## 源码采用规则

- 优先迁入 AionsHome 已有的真实模块；不再仅根据界面或说明重新模仿。
- 只搬当前需要的依赖链，不整仓复制，不预先搬摄像头、音乐、基金、壁纸等未决定功能。
- 迁入的代码记录原文件与来源提交；保留适用的版权和 MIT 许可声明。
- 小家的身份、界面与数据规则优先；AionsHome 中与这些规则冲突的个人配置不直接带入。
- 世界书、上下文压缩和长期记忆先划清职责，重复功能只保留一套。

源码来源：

- 上游：[death34018-hue/AionsHome](https://github.com/death34018-hue/AionsHome)
- 迁移工作副本：`D:\Codex\AionsHome`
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

`C:\Users\33047\AppData\Local\AionsHome\codex-chat` 仍是正在使用的 Codex 认证与状态数据，不属于重复源码，不能作为旧代码删除。

## 开发与验证

当前联合启动与测试：

```powershell
npm start
npm test
.\.venv\Scripts\python.exe -m unittest discover -s server -p 'test_*.py'
```

要求 Node.js 24 或更高版本。真实密钥、数据库、上传文件和本机运行数据不得提交到 Git。

`start-relay.ps1` 先在 `127.0.0.1:8092` 隐藏启动 Node executor，确认内部鉴权健康后，再以前台 FastAPI 启动 `127.0.0.1:8787`。Node 不可用时，Codex 文字聊天、历史、会话、附件和 SSE 仍可用；非 Codex provider、设置和 Push 返回通用 503。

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
