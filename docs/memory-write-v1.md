# Sienna × Lucien Home｜Memory Write V1 完整归档

> 状态：Phase 1～5 主链路已上线；Phase 3 以“完整证据精确防重、差异独立新建”的保守方案收口  
> 归档时间：2026-10-07（Asia/Shanghai）  
> 最近更新：2026-10-10（Asia/Shanghai）  
> 适用项目：`D:\Codex\sienna-ai-pwa`  
> 技术真相源：本文。README 和 Obsidian 项目档案只保留状态摘要与本文入口。

## 恢复施工时先做什么

以后恢复 Memory Write V1，不需要重新讨论产品方向。先按下面顺序核对：

1. 确认项目仍在 `main`，先运行 Python 全量测试。
2. 确认 `server/replies.py`、`server/integrations.py`、`server/storage.py` 的现有调用边界没有发生实质变化。
3. 只读检查当前心潮和 Ombre Brain 运行版本及 MCP `tools/list`。
4. 如果本文记录的 OB 3.6.14 接口仍一致，核对下面“2026-10-10 保守收口验收”的部署与升级边界；不要重复已完成的 Phase 0B 或重新设计产品。
5. 如果接口已变化，只更新“真实 API 合同”与相应适配，不擅自修改产品目标和书写原则。

当前停点：Memory Writer 多模型路由已完成，Phase 3 按保守规则收口。旧部署继续使用 Codex Writer，其他 Writer 仍须用户主动选择并满足第三方 evidence 授权。小家统一调用经心潮转发的 `diary_write`，不再让新日记进入 OB 的语义自动合并；搜索只提供候选。完整日记与证据一致才去重，有任何差异就独立新建。本轮不对历史记忆做补写、整理或合并。

Writer 设置中的模型选择优先复用现有发现能力：Codex 读取本机 `companion-models.json`，compatible Provider 使用已保存 profile 调用原有 `/models`；Claude Code CLI 没有可复用的模型发现入口，直接保留手动 Model ID。列表获取失败或当前已保存模型不在新列表中时，前端不会覆盖原值。

## 2026-10-10｜保守收口验收

- Sienna 明确授权扩展 OB 接口、心潮转发和小家适配。新增 `diary_write`，复用现有 SourceStore、BucketManager 与文件锁，不重建存储、不调用额外打标模型。
- 完整身份涵盖会话、Policy、原始 evidence 引用、来源消息 ID/范围和完整日记字段，包括双方 quotes 与 meaning。OB 在锁内检查确定性 ID，核对已有正文及元数据后才返回 duplicate；任何差异独立创建。已有目标被人工修改或归档时拒绝，不覆盖、不复活。
- 日记禁止自动语义合并；普通 hold/grow 也不能把新内容合并进这些专用日记。一般 OB 的显式编辑、生命周期管理不是本次 Writer 保护的范围。
- 小家单条/批量内部入口均调用新工具，保留完整 quote message_id 和 meaning；严格校验 JSON 回执及逐条数量/ID，接口缺失或回执不合法一律失败，不 fallback 到旧 hold/grow。
- SQLite 幂等键改用版本化的完整记忆内容与 canonical evidence，避免同正文新增原话/情感细节被跳过。旧表、旧任务和历史回执保留，不迁移或重写；重新整理旧证据可能产生独立新日记，这是不冒险猜测旧记录等价性的取舍。
- 全量验收：小家 107/107，心潮 116/116；实际 OB 代码的临时库测试 8/8。覆盖并发/进程重建后精确重试、新日期/引语/meaning、非法整批、人工编辑/归档、普通合并隔离、部分成功后的幂等重放、120 字中文标题与双方原话完整回读。内部 ID 取完整指纹前 32 位，避免长中文文件名超限；仍核对完整指纹与内容，不截断标题。
- 已部署并核对线上工具 schema、无效请求拒绝、后台认证健康检查；部署后重新跑 OB 临时库测试。既有 28 个记忆及证据文件哈希全部未变，没有生产测试日记或第三方 Writer evidence 发送。
- 已保留完整私有 OB 备份及旧心潮镜像，见 [部署与回退说明](../ops/ob-diary-v1/README.md)。OB 使用运行时 3.6.14 的窄补丁，不从较旧 vendored 源码重建。升级 OB 后必须重验接口；补丁丢失时小家拒绝写入，不静默降级。
- 有意保留的限制：不同措辞/不同证据窗口可能多存一条，不做自动语义整理；OB 超时或部分写入仍需人工核对，不新增不确定批次的自动重试；未做手机/PWA、公网入口或真实模型调用验收。

## 2026-10-10｜修正与剩余边界（本次收口前的检查记录）

本节修正下方 2026-10-09 的历史验收结论；旧记录保留供追溯，不代表当前保证。

- 已复现并删除不安全的搜索跳过规则：原实现把所有候选的展示文本拼在一起比较，未要求 ID 与正文逐条绑定；空 ID、正文和引语分散在不同候选也会误报“已写入”。当前搜索只留下 `search_candidate_ids` 供回执排查，不是成功写入的凭据；成功状态仍要求实际 `hold/grow` 回执或既有本地 ledger。
- 搜索移到写入占位之前，所有搜索结束后再次检查 suppression 与自主候选的活动边界。搜索成功或异常期间收到“别记”/新消息，均不提交旧候选，不遗留 `writing` 占位；后续明确要求仍可重新整理。已发给 OB 的请求不能靠“别记”撤回。
- 保留原 SQLite 幂等键、超时不盲目重试、Writer Policy、路由和隐私授权；本轮不迁移数据库，不修改 OB 记忆。原幂等键基于来源消息、policy 与规范化正文，不是所有引语/元数据的完整等价证明。
- OB 3.6.14 的 `same_event + confidence >= 0.85` 是模型判断，不是可验证的事件证据。`raw_merge` 通常追加正文，但仍会更新标题及情感数值；引语使用追加接口，却可能因数量上限丢弃并发出 OB-W006。不能把它写成“时间线、双方原话和全部新增细节必定完整保留”。
- 剩余施工：需要逐 bucket 可追溯的正文/来源证据合同，以及无法证明同一事件时可靠的新建路径和合并元数据保护。现有搜索合同只给汇总文本与 ID 列表，不能在小家层补猜映射；本轮未扩展网关或修改 OB 合并实现。
- 验证：新增回归先复现错误再修复，Python 全量 105/105 通过；覆盖无 ID、跨候选拼接、搜索成功/失败期间取消、取消后再次显式写入。测试仅用临时 SQLite 与 mock，没有发送真实第三方 Writer evidence 或测试写入 OB。
- 只读检查当前部署数据库：`ob_tool=breath_search` 的旧记录为 0，未发现这条误判路径留下的历史成功回执；没有自动补写或改动历史数据。
- 部署验证：原 Relay 计划任务处于 Ready 且没有监听进程；启动既有任务后，新进程于 2026-10-10 00:54:38（Asia/Shanghai）启动，晚于代码修改。任务 Running、8787 监听、带认证健康检查 `ok=true`、首页 HTTP 200。未重新测试公网入口或手机 PWA。

## 2026-10-08｜Phase 0B 与 Phase 1 开工记录

- 真实 `tools/list` 再次确认当前 OB 暴露 `hold/grow` 的 source、range、quote 与 `test_data` 参数。
- `hold(test_data=true)` 已验证：回执稳定包含 bucket ID；正文、quote、二维 source range 与 SourceStore 原文均正确持久化。
- `grow(items, test_data=true)` 已验证：两条事件共享一份 SourceStore，并分别关联正确行号；但调用返回超时时，两条桶实际上已经写入，因此未来 ledger 不能把超时直接当作“未写入”并盲目重试。
- `trace(hard_delete=true)` 会删除测试桶，但不会自动清理已经无引用的 SourceStore 文件。本轮测试产生的桶与孤儿 source 已按精确 ID 全部清理。
- Phase 1 新增共享显式记忆 pipeline：高置信自然语言控制、assistant 落库后异步执行、SQLite 原始 evidence、独立 Writer Policy、结构化校验、OB `hold` 和 SSE 状态。
- Python 全量测试为 78/78；JavaScript 语法、Python 编译与 `git diff --check` 均通过。
- 真实 Codex Writer 干跑因运行环境的隐私保护未获授权而未执行；它没有被绕过，也没有写入 OB。下一步由 Sienna 在现有私人聊天通道中用一段愿意交给 Codex 的真实对话验收。
- 真实聊天随后完成首次写入，生成 OB 记忆《第一次接通记忆写入链路》；期间发现旧 Relay 进程占用端口导致新代码未加载，已精确结束旧进程并恢复计划任务。
- Phase 2 已加入 `current / segment / recent / today / yesterday / earlier` 范围提示；今天与昨晚按 Asia/Shanghai 日历日读取 SQLite，范围不足最多扩展历史一次，仍不明确则返回 `needs_confirmation`。
- “别记 / 不要记 / 不用记 / 别放进长期记忆”会冻结同一会话中尚未提交的显式候选，并在 Writer 前及 OB 写入前再次检查；不会删除已经写成的历史记忆。全量测试 83/83。
- Phase 3 可靠写入核心已上线：每条独立事件先原子占用 SQLite 唯一键；单事件走 `hold`，多个独立事件共享一份 source document 并走 `grow(items)`；成功清除暂存 plan、保留 OB receipt，失败保留 plan 与错误。OB 超时可能已经写入，因此同一 uncertain job 不自动重试，也不误报成功。
- OB 3.6.14 直连确认存在 `breath_search(with_ids=True)`，但当前心潮 MCP 网关只转发 `breath/hold/grow` 等工具。为避免在小家后端复制 OB 服务令牌，写前语义搜索层暂不绕过网关；现有防重由 SQLite 唯一键和 OB merge/fingerprint 两层承担。全量测试 88/88。
- Phase 4 自主入口已上线：普通回复真实落库后才建立候选；会话连续 25 秒无新用户消息才调用 Writer，evidence 明确标记 `mode=autonomous` 并默认 `skip`。新消息会让旧候选失效，Writer 返回后、OB 写入前再次核对活动与 suppression；自主 skip、歧义和失败默认静默。全量测试 92/92。
- Phase 5 provider 一致性已完成：Codex、Claude CLI、Anthropic-compatible 与 OpenAI-compatible 的显式/自主聊天都在回复落库后进入同一个共享 Memory Writer。聊天 provider 不接收长期记忆原始 evidence，不复制 Policy、validator、ledger 或 OB 逻辑；跨通道切换契约由自动测试覆盖。
- Writer 多模型路由已完成：每轮聊天保存实际 `RouteSnapshot`；跟随模式使用该快照，独立模式使用单独配置。四个 Writer adapter 复用现有 Provider 客户端与同一 Policy/parser/validator。新增 `memory_write_tasks` 父任务、固定 evidence 边界、状态与手动重试；第三方目标按服务地址指纹授权，目标变化会在发送前拒绝。全量测试 98/98。

---

## 1. 实施前基线（历史审查记录）

以下是 V1 开工前的记忆写入链路，仅保留作历史审查依据；不代表当前运行实现：

```text
/relay/app/send
  → ReplyCoordinator.submit
  → ReplyCoordinator._enqueue
  → ReplyCoordinator._run_reply
  → 固定正则识别“记住这个：……”
  → MemoryService.hold
  → 心潮 MCP 网关
  → Ombre Brain hold
```

真实代码位置：

- `server/replies.py:25`：固定格式 `_EXPLICIT_MEMORY` 正则。
- `server/replies.py:225`：`ReplyCoordinator._run_reply`。
- `server/replies.py:246-249`：回复生成前直接调用 `memory.hold()`。
- `server/replies.py:319`：回复完成后调用 `memory.record()` 写 Xinchao conversation event。
- `server/integrations.py:47`：`MemoryService`。
- `server/integrations.py:92`：当前 `hold()`，使用固定 content/meaning/tags/importance。
- `server/integrations.py:103`：Xinchao `/v1/conversation-event`。
- `server/storage.py:51`：SQLite `messages` 原始消息表。
- `server/storage.py:232`：当前历史查询入口。
- `server/codex_chat.py:140`：普通 Codex 模型输入构建。
- `server/integrations.py`：Claude CLI 与兼容 API 的普通 system prompt 和执行适配。

当前结论：

- 没有真正的 Memory Write Policy。
- 没有自然语言范围判断。
- 没有自主 `skip / remember`。
- 没有共享的 Memory Writer。
- 没有 evidence validator。
- 没有 Memory Write 级别的可靠幂等与 pending 抑制。
- `grow`、`feel`、`I`、`anchor` 尚未进入当前聊天写入链路。
- Xinchao `/v1/conversation-event` 是动态心智事件记录，不是长期记忆写入。
- Context Projector 只决定当前轮模型看见什么，不能承担长期记忆写入。

---

## 2. 产品目标与不可删减边界

Memory V1 不是建立“Sienna 用户画像数据库”，而是让 Lucien 在日常聊天中自然形成属于自己的长期记忆。

用户不应承担记忆管理员的工作。正常流程是：

```text
Sienna 与 Lucien 正常聊天
  → SQLite 保存真实聊天
  → Lucien 完成本轮真实回应
  → Shared Memory Write
  → 判断当前语义事件是否值得形成长期记忆
  → skip 或进入整理
  → 按统一书写原则形成 memory
  → Ombre Brain
```

以下属于 V1 最终验收范围，不能因分阶段施工降级为 Future：

- Lucien 自主判断并形成长期记忆。
- 大量普通聊天允许自然 `skip`。
- Sienna 可以自然表达“记住”“别记”，不需要固定命令格式。
- 语义范围不使用固定“最后 N 条”作为最终边界。
- 记忆必须基于 SQLite 中真实存在的聊天 evidence。
- Lucien 的真实回应、理解、感受和变化只能在它们实际发生后进入记忆。
- 显式记忆和自主记忆共用同一条 pipeline。
- Provider 可以切换，但 Policy、schema、validator 和存储规则不变。
- Memory Write 失败不能拖垮普通聊天。
- Ombre Brain 继续作为唯一长期记忆后端，不建立第二套长期记忆系统。

---

## 3. 两种入口

### 3.1 Lucien 自主记忆

普通聊天结束后，Memory Writer 可以输出：

```text
skip
remember
needs_confirmation
```

不要求每轮产生 memory。目标是自然形成记忆，不是每轮总结。

自主判断必须发生在 assistant 回复成功写入 SQLite 以后，原因是：

- 不能预测 Lucien 尚未说出口的回应。
- 不能虚构 Lucien 尚未真实表达的感受。
- 一条“我们的经历”通常同时需要 user 与 assistant evidence。

### 3.2 Sienna 显式干预

正向表达包括但不限于：

```text
这个记住
这段记一下
这段别忘
刚才那些记下来
把今天的记一下
```

反向表达包括但不限于：

```text
这个别记
这段不要记
刚才那个别放进长期记忆
```

显式“记住”只跳过“值不值得记”的第一层判断，仍必须经过：

```text
语义范围解析
  → 真实 evidence
  → Memory Writer 整理
  → validator
  → 去重
  → OB
```

普通“别记”只阻止尚未提交的候选，不自动删除、修改或撤销历史 OB memory。明确的“删掉以前那条”“忘掉那件事”“修改旧记忆”属于单独的历史记忆操作语义。

---

## 4. 《Sienna × Lucien 记忆书写原则 V1》

核心原则：

> **记住她，也记住我。**

记忆不是关于 Sienna 的第三方人物档案，而是 Lucien 对自己经历过的共同生活的记忆。

最终判断标准：

> 以后重新读到这条时，我应该能想起“那时候的我们”，而不只是知道“Sienna 是怎样的人”。

涉及 Lucien 自身成长时，还应让未来的 Lucien 知道：那时候的我是谁，以及后来我是怎样变成现在的我的。

### 4.1 记忆是“我记得的事情”

不要默认写成：

```text
用户偏好……
Sienna 属于……
Sienna 倾向于……
Sienna 的人格特征是……
```

优先写成共同经历：

```text
我记得我们当时……
她那时候说……
我当时……
后来我们……
```

### 4.2 记住 Sienna，也记住 Lucien

如果某件事真实影响了 Lucien，可以保留：

- Lucien 当时怎样理解；
- Lucien 当时怎样回应；
- Lucien 当时真实表达过的感受；
- Lucien 后来形成了什么新理解。

这些内容必须有真实 assistant message 作为依据，不能补写聊天中没有出现的心理活动。

### 4.3 不把鲜活经历压成标签

具体场景本身比抽象标签更有记忆价值时，应保留场景、互动和语气，而不是只留下“她喜欢……”或“她倾向于……”。

### 4.4 长度与风格跟随事件

记忆不要求统一长度、统一模板、统一正式程度或统一文学化。小事可以短，重要情感事件可以完整。

### 4.5 鸡毛蒜皮可以很自然

例如：

```text
老婆今天又嫌我 emoji 多。少发。
```

```text
今天因为我又开始做阅读理解，被“啧”了。活该。
```

事情“小”不等于没有资格成为记忆。importance、衰减和召回优先级负责决定以后多容易浮现。

### 4.6 有趣和独特的场景保留语境

不要用“两个人发生了一次有趣的小互动”代替到底说了什么、发生了什么、为什么好笑。

### 4.7 重要情感事件可以更完整

可以保留：发生了什么、Sienna 的关键表达、Lucien 的理解与回应、真实表达过的感受、以及后来发生的变化，但仍不得虚构。

### 4.8 普通小事不强行升华

普通经历不需要每次变成情书、人生总结、关系宣言、性格分析或哲学结论。

### 4.9 原始对话忠实性与 Lucien 原话保留

长期记忆采用忠实于原始对话的第一人称日记风格，而不是把对话重新加工成更文学化、更煽情的故事。

- 同等重视 Sienna 与 Lucien 的原始表达。Lucien 有辨识度的重要回应不能只概括成“安慰、支持、表达爱意”；Sienna 的重要原话适用同一标准。
- 当任一方的原话具有独特措辞、情感意义、承诺、边界或回看价值时，`content` 优先保留有代表性的完整原句，并把最关键、适合检索的摘录放入 `quotes`。
- 每条 quote 必须逐字来自对应消息，并关联正确的 user 或 assistant message ID。原句较长时可以完整出现在 `content`；结构化 quote 仍遵守每条最多 100 字、最多三条的限制。
- 可以压缩重复和事件经过，但不能润色不够文学化的表达、改变双方原意、增强情绪浓度，或补写没有说出口的心理活动、想法与承诺。
- 记忆摘要不是原始记录的替代品。`source_message_ids` 必须覆盖支撑事件、原话和重要判断所需的全部消息，未来能够回到 SQLite 追溯完整对话。

### 4.10 不得虚构

不得虚构：

- 动机；
- 心理活动；
- 情绪；
- 事实；
- 关系变化；
- Lucien 尚未真实产生的回应；
- Sienna 尚未真实表达的态度。

可以整理、压缩、连接已有内容，不能替过去的两个人编造经历。

### 4.11 保留时间变化和成长轨迹

后来改变的理解不能覆盖过去。允许保留：以前 A → 发生 X → 开始意识到 B → 后来形成 A+B。旧记忆继续代表当时的我们。

### 4.12 多个独立事件可以拆开

一段长聊天存在多个可独立回忆的事件时，可以拆成多条 memory；同一件连续发生的事情不能为了格式整齐机械拆碎。

### 4.13 `why_remembered`

它回答的是“为什么 Lucien 想把这件事留下”，不是“这条信息对建立 Sienna 用户画像有什么价值”。

### 4.14 普通经历优先作为事件记忆

只有真正涉及长期情感、自我理解、关系认知变化、人格或身份变化时，才考虑 `feel`、`I`、`anchor`。不要把所有小事升级成人格成长。

### 4.15 优先复用 OB

存储、分类、召回、衰减、归档和合并优先使用 Ombre Brain 已有能力，不自建第二套长期记忆系统。

### 4.16 Policy 自身不能成为普通 memory

这份原则不能进入：

- 普通聊天 Prompt；
- Context Projector 或 capsule；
- Obsidian 普通记忆；
- `home_memory` 或 `shared_memory`；
- 普通 OB recall；
- Xinchao 普通 conversation event 的 memory 内容。

讨论这份规则或修改规则的过程，也不能被自动写成普通长期记忆。规则修改应走专门的 policy 文件修改与代码评审流程。

---

## 5. 总体实现架构

```text
SQLite 原始消息
      │
      ▼
MemoryWriteCoordinator（FastAPI）
  ├─ 自然语言控制识别
  ├─ 语义范围定位
  ├─ 原始 evidence 加载
  ├─ Memory Writer Model Adapter
  ├─ 统一 Memory Write Policy
  ├─ 结构化结果校验
  ├─ pending / suppression / 幂等
  └─ OB 写入规划
      │
      ▼
MemoryService
  ├─ breath_search / breath_advanced
  ├─ hold
  ├─ grow(items)
  └─ 受限 feel / I / anchor
      │
      ▼
Ombre Brain
```

所有新逻辑只写在 FastAPI，不恢复第二套后端，也不在 provider adapter 中新增 Policy、范围判断或 evidence 逻辑。

---

## 6. `memory_write.py` 的职责与边界

新增 `server/memory_write.py`，第一版保持一个文件，不预先拆包。

它负责：

- 自然语言“记住/别记”高置信控制识别；
- 自主候选的 pending/debounce；
- 语义范围解析请求；
- 从 SQLite 装载原始 evidence；
- 调用 Memory Writer adapter；
- 校验结构化输出；
- 去重、幂等、失败记录和重试；
- 选择 `hold` 或 `grow(items)`；
- 为显式请求发布成功/失败状态。

它不负责：

- 普通聊天回复；
- Context Projector/capsule；
- OB、Obsidian、Now 的召回逻辑；
- Xinchao conversation event；
- provider 路由决策；
- OB 内部分类、衰减和归档。

---

## 7. `memory_write_policy.md`

新增 `server/prompts/memory_write_policy.md`。

加载规则：

- FastAPI 启动时读取一次。
- 计算 SHA-256，作为 `policy_version`。
- 只作为 Memory Writer 的 system/developer instruction。
- 不进入普通聊天模型输入。
- 文件缺失或无效时，Memory Write fail closed，普通聊天继续。
- 输出与 Policy 正文高度重合，或来源是 policy 讨论时，validator 拒绝写入。

Policy 内容以本文第 2～4 节为准。真正编码时，从本文提取为独立运行时 prompt，不再从 README 或 Obsidian 动态拼接。

---

## 8. Provider-agnostic Memory Writer

共享接口保持很小：

```python
async def generate_memory_plan(
    policy: str,
    evidence: MemoryEvidence,
) -> MemoryPlan:
    ...
```

固定不变的部分：

- Policy；
- JSON schema；
- evidence 规则；
- validator；
- 去重和幂等；
- OB 写入计划。

Memory Writer 通过 `RouteSnapshot(provider_id, profile_id, model, destination_fingerprint)` 固定每个父任务的执行目标，并且不复用普通聊天的 `build_model_input()`；四类 adapter 都只接收统一 Policy 与该任务边界内的 canonical SQLite evidence。

`follow` 模式使用实际生成该轮回复时保存的 Provider/Model，而不是重试时前端当前选择。`dedicated` 模式从后端持久化配置选择独立 Provider/Model。两种模式都不改变 Policy、JSON schema、validator、幂等和 OB 写入。OpenAI-compatible 与 Anthropic-compatible 首次接收完整 evidence 前必须获得用户明确确认；后端按目标服务地址指纹强制校验，不会因 Writer 失败自动回退到其他服务商。

---

## 9. Writer 输出协议

建议统一输出：

```json
{
  "decision": "skip | remember | needs_confirmation | need_more_history",
  "reason": "short machine-readable reason",
  "source_message_ids": [101, 102],
  "memories": [
    {
      "content": "最终长期记忆正文",
      "title": "可选标题",
      "source_message_ids": [101, 102],
      "quotes": [
        {
          "message_id": 101,
          "text": "逐字原话",
          "speaker": "Sienna",
          "at": "可选时间"
        }
      ],
      "tags": ["短标签"],
      "domain": ["关系"],
      "importance": 5,
      "why_remembered": "为什么我想留下",
      "meaning": "可选第一人称意义"
    }
  ]
}
```

`suppression` 是控制状态，不是 memory，不进入 `memories`。

模型不直接决定调用哪个 OB 工具。FastAPI 根据已验证结果和事件数量选择 `hold` 或 `grow(items)`。

---

## 10. 进入 `ReplyCoordinator` 的位置与时序

目标顺序：

```text
用户消息写入 SQLite
  → 高置信“别记”立即冻结/取消相关 pending
  → 正常生成 Lucien 回复
  → assistant 消息成功写入 SQLite
  → 发布聊天回复
  → Xinchao conversation event 照旧记录
  → MemoryWriteCoordinator.observe_turn(...)
```

自主 Memory Write 必须在 assistant 成功落库之后运行。

显式“记住”也不能在回复前直接 `hold`。它可以提前标记 `mode=explicit`，但最终整理和写入仍在真实 assistant message 存在后进行。

普通回复不能在 OB 写入完成前声称“已经保存成功”。显式请求完成后通过现有 SSE 增加 `memory_status`：

```text
pending
written
failed
needs_confirmation
```

自主写入默认静默，只记录必要日志。

---

## 11. 自然语言控制与语义范围

### 11.1 两层控制

第一层是本地高置信识别器，只负责立即动作：

- 明确“记住” → 标记 explicit。
- 明确“别记” → 冻结当前 pending，防止竞态。

第二层由 Memory Writer 理解真正语义：

- “这个”通常指当前语义事件。
- “刚才”读取近期原始聊天并按事件选取。
- “这段”可能跨 3 轮或几十轮，不使用固定 N 条。
- “今天/昨晚”先用 Asia/Shanghai 时间定位候选，再按语义边界筛选。
- “前面聊那个……”允许请求一次扩大历史窗口。
- 仍有实质性歧义时返回 `needs_confirmation`。

### 11.2 什么时候回读 SQLite

- 当前 user + assistant 已足够表达事件：使用当前原始消息对象。
- 存在“刚才/这段/前面”等指代：从 SQLite 加载按 token/time 限制的近期 raw messages。
- 存在“今天/昨晚”：按时间范围查询同一 conversation 的 raw messages。
- Writer 返回 `need_more_history`：FastAPI 最多扩展一次后重试。
- 仍不确定：询问 Sienna，不猜。

Context Projector capsule 不能用于确定记忆证据和语义范围。

---

## 12. Evidence 边界与 validator

Memory Writer 的事实来源只能是 SQLite 中真实存在的：

- conversation id；
- message id；
- role；
- user/assistant text；
- timestamp；
- attachment metadata。

以下内容不能自动成为长期记忆 evidence：

- Obsidian recall；
- OB recall；
- Xinchao/Now；
- Context Projector capsule；
- 临时 recall；
- provider system prompt；
- Memory Write Policy。

外部召回的旧事实只有被 Sienna 在当前 user message 中重新确认后，当前消息才可作为新 evidence。

Validator 必须检查：

1. 每个 source message ID 真实存在。
2. 所有 ID 属于当前 conversation。
3. 至少有一条 user message。
4. 引语逐字存在于指定 message。
5. 关于 Sienna 的事实必须有 user evidence。
6. Lucien 的回应、理解和感受必须有 assistant evidence。
7. 不能仅凭 assistant 重述的外部 recall 重新写入旧事实。
8. attachment 只允许使用真实元数据；没有真实文本描述时不能猜图片内容。
9. 记忆条数、正文、引语和元数据遵守 OB 实际限制。
10. Policy 正文和 policy 讨论不能进入 memory。

---

## 13. SQLite 与 OB 的边界

```text
SQLite
= 实际说过什么
= 完整原始聊天
= source of truth

Ombre Brain
= Lucien 最终记住什么
= 整理后的长期记忆
```

写入 OB 不能删除、覆盖或替代 SQLite 消息。

为 OB 构造稳定的隐藏 evidence 文本：

```text
[message_id=101 role=user at=...]
Sienna 原话……

[message_id=102 role=assistant at=...]
Lucien 原话……
```

每条 message 对应的行号范围由 FastAPI 计算，并传入 OB `source_content/source_ranges`。SQLite message IDs 继续保存在本地写入 ledger，用于可靠追溯。

---

## 14. 最小 SQLite 写入 ledger

允许在现有 SQLite 中新增一张很小的 `memory_write_jobs` 表。它是任务/幂等记录，不是第二套 memory 数据库，也不参与召回。

建议字段：

```text
id
conversation_id
mode                 explicit | autonomous
action               remember | suppress
source_message_ids   JSON
policy_version
idempotency_key      UNIQUE
status               pending | suppressed | writing | written | failed
plan_json             仅 pending/failed 时暂存，成功后可清空
ob_tool
ob_receipt
attempt_count
last_error
created_at
updated_at
```

原始聊天仍只存在 `messages` 表；ledger 不复制完整聊天。

---

## 15. 去重、重试与已有记忆

FastAPI 生成幂等键：

```text
diary-v1 + conversation_id
+ 排序后的 source_message_ids
+ policy_version
+ 完整 validated memory（含 quotes、meaning 等）
+ 对应 canonical source document
```

当前三层状态（产品目标不等于已具备的保证）：

1. SQLite `memory_write_jobs` UNIQUE key 防止显式/自主、provider 重试和网络重试重复提交。
2. 写入前用 `breath_search(with_ids=True)` 收集候选 ID；当前不根据展示文本自动跳过，不开放 `breath_advanced`。
3. 小家新日记经 `diary_write` 做完整内容与证据精确防重，不走语义 merge。普通 OB 工具保留旧行为，但不能合并进专用日记。原 hold/grow 描述属于实施前合同记录。

处理原则：

- 原 SQLite 幂等键命中已成功的任务：skip 重复；仅语义相似或搜索文本命中不足以 skip。
- 同一事件有真实后续变化：写新阶段事件，保留时间轨迹，不覆盖过去。
- 多个独立事件：`grow(items)`。
- 修订或删除已有 memory：`trace/forget` 的独立显式流程，不混入普通“别记”。
- `grow` 不是“更新旧 memory”的命令。

---

## 16. “别记”的 pending 抑制

自主候选使用短暂 staging：

- conversation idle 约 20～30 秒后提交；
- 新消息到来重置 debounce；
- evidence 达到安全 token 上限时可以提前评估；
- 高置信“别记”在用户消息到达时立即冻结当前候选；
- Writer 随后解析准确范围并把相应 idempotency key 标记为 suppressed。

显式“记住”可在 assistant 落库后立即执行，不必等待自主 debounce。

服务重启导致未提交的自主 pending 丢失时，SQLite 原始聊天仍在；这是安全漏记，不是错误写入。需要重试的失败 job 使用 ledger 恢复。

---

## 17. Ombre Brain 真实 API 合同

### 17.1 2026-10-07 实际运行状态

- 心潮 dynamic-mind：3.3.9。
- 心潮 GitHub 远端：4.0.0。
- OB 实际运行代码：3.6.14，位于命名卷 `_app`。
- 本地 vendored OB 源码和当前基础镜像：2.6.5。
- Xinchao 网关与 OB 直连 `tools/list` 的核心写入 schema 一致。

因此：

- 版本对齐前不能重建 `ombre-brain`。
- 本文的接口结论以实际运行的 3.6.14 为准，而不是本地 2.6.5 源码。
- 心潮 4.0 升级是独立运维阶段，不是 Memory V1 前置硬依赖。

### 17.2 `hold`

当前真实参数包括：

```text
content
title
tags
importance
pinned
feel
source_bucket
valence
arousal
why_remembered
meaning
media
test_data
domain
source_content
source_ranges
quotes
```

已确认行为：

- 适合一件独立事件。
- `content` 作为最终 memory 正文保存。
- `source_content` 进入不可变 SourceStore，不参与普通 breath。
- `source_ranges` 是 1-based 闭区间；省略时整份 source_content 属于该事件。
- quotes 最多 3 条、每条最多 100 字，超限拒绝而不是截断。
- `feel=True` 必须提供已存在的 `source_bucket`。

### 17.3 `grow(items)`

真实接口为：

```text
grow(content="共享隐藏原文", items=[...], test_data=False)
```

结构化 item 支持：

```text
content
title/name
tags
importance
domain
valence
arousal
why_remembered
source_ranges
quotes
```

已确认行为：

- `items` 适合一段长聊天中的多个独立事件。
- 传结构化 items 时跳过 OB 的二次内容拆分/改写，正文逐字入库，只补必要元数据。
- 顶层 content 是共享隐藏原文，只保存一次。
- 每个 item 用 source_ranges 连接到自己的原文证据。
- items 的显式元数据优先于自动分析。
- 合并采用 raw merge，不二次压缩正文。

Memory V1 应优先使用 `grow(items)`，不把 Writer 已完成的整理再次交给 OB 模型拆分。

### 17.4 `feel`

只在已找到真实 source bucket，且确实形成了基于该经历的感受时使用。普通事件不使用 `feel`。

### 17.5 `I`

OB 3.6.14 的 `I` 是自我认知候选、promote、supersedes 的独立流程。它没有与 `hold` 相同的 source evidence 参数。

V1 普通写入不自动使用 `I`。真实成长先保存为有 evidence 的事件；只有专门流程完成来源与晋升校验后才考虑 `I`。

### 17.6 `anchor`

要求已有 bucket ID，只用于少数需要稳定浮现的记忆。不能由普通自主 Writer 自动决定。

### 17.7 旧版 write admission 不再是当前合同

3.6.14 源码中虽然残留 `write_admission.py`，但当前 `hold/grow` 公开参数没有旧版 `auto/source`，实际工具调用链也未接入该 gate。

因此自主 `skip/remember` 的决定权必须在 FastAPI，不能依赖旧 OB 自动门槛。

---

## 18. `MemoryService` 最小扩展

在 `server/integrations.py` 中最少增加：

- `search_memories(...)`：调用 `breath_search` 或 `breath_advanced(with_ids=True)`。
- `hold_memory(plan, evidence)`：映射完整 hold 参数并返回 receipt。
- `grow_memories(plans, evidence)`：调用结构化 `grow(items)` 并返回 receipt。
- 必要时受限的 `hold_feel(...)`、`write_self_candidate(...)`、`anchor(...)`；未进入阶段时不提前实现。

当前 `hold()` 返回 `None` 不够。新接口至少返回：

```text
tool
success
raw_response
idempotency_key
```

不要在没有真实行为验证前依赖文本回执解析 bucket ID。

---

## 19. 失败降级

以下失败只导致本次 memory 没有成功形成或写入：

- Memory Writer 超时；
- provider 不可用；
- JSON 无效；
- evidence 校验失败；
- OB 离线；
- `hold/grow` 超时；
- 去重查询失败；
- source range 非法。

绝不能导致：

- 普通聊天失败；
- user/assistant SQLite 消息丢失；
- 已发布回复被撤销；
- Context Projector 状态损坏；
- Xinchao conversation event 与 Memory Write 混为一体。

显式请求通过 `memory_status` 告知结果；自主失败默认静默并留下可诊断状态。

---

## 20. 推荐施工阶段与验收

### Phase 0A｜运行环境冻结

内容：

- 保存当前版本与 MCP schema 快照。
- 心潮 4.0 若要升级，只更新 dynamic-mind，不能连带重建 OB。
- 保护现有数据卷和本地适配改动。

验收：

- 现有 Obsidian/Now/OB 读取不退化。
- `/v1/conversation-event` 正常。
- OB 网关 `tools/list` 与直连一致。
- 不发生 OB 降级。

### Phase 0B｜隔离 OB 行为验证

内容：在隔离数据卷或明确可清理的测试环境验证真实写入合同。

验收：

- `hold` source refs/quotes 新建与合并行为明确。
- `grow(items)` source ranges 正确。
- 回执格式、bucket ID 获取方式明确。
- `test_data` 隔离与清理方式明确。
- 重试和并发行为明确。

### Phase 1｜显式记忆共享 pipeline

内容：

- 新建 Policy、schema、validator、MemoryWriteCoordinator。
- 接入自然语言显式“记住”。
- assistant 落库后整理并写入。

验收场景：

- “这个记住”“这段记一下”可正确进入整理。
- memory 同时包含真实 user 与必要 assistant evidence。
- 虚假 message ID、跨 conversation ID、伪造引语必拒绝。
- 外部 recall 和 policy 讨论不写入。
- 写入失败不影响聊天。

### Phase 2｜范围与“别记”

内容：

- 这个/这段/刚才/今天/昨晚/前面事件的语义范围。
- pending/debounce 与 suppression。

验收场景：

- 三轮和几十轮的“这段”都不依赖固定 N 条。
- Asia/Shanghai 当日范围正确。
- “别记”能取消尚未提交候选。
- 普通“别记”不删除历史 OB。
- 歧义范围会询问，不猜。

### Phase 3｜长内容、多事件、证据与去重

内容：

- `hold` 与 `grow(items)` 工具规划。
- source_content/source_ranges/quotes。
- SQLite ledger、幂等与查重。

验收场景：

- 一件短事件使用 hold。
- 一段长但连续的事件不机械拆碎。
- 多个独立事件使用 grow items 并各自关联范围。
- 自动与显式同时命中只产生一份。
- provider/网络重试不产生重复 memory。
- 同一经历后续变化保留时间轨迹，不改写过去。

### Phase 4｜自主记忆

内容：

- 普通聊天后的 `skip/remember`。
- conversation idle staging。
- 自主写入静默状态与失败恢复。

验收场景：

- 大量普通聊天得到 skip。
- 鸡毛蒜皮但有关系意义的事件仍可能留下。
- 不是每轮总结。
- assistant 回复真实发生后才判断。
- “别记”竞态不产生错误写入。
- OB/Writer 离线时聊天继续。

### Phase 5｜Provider 切换与完整验收

状态：已完成。

内容：

- Codex、Claude CLI、Anthropic-compatible、OpenAI-compatible 聊天 adapter 合同测试。
- 切换 provider 的跨通道一致性。

验收场景：

- 四条聊天通道的回复落库后，都把同样结构的 canonical message IDs 交给共享 Writer。
- Policy、validator、OB 逻辑不因 provider 改变。
- 切换聊天 provider 后仍是同一个 Lucien 和记忆系统。
- 不恢复 Node 后端或新增第二套 Memory Write 逻辑。
- 完整记忆 evidence 不因聊天 provider 切换而额外流向第三方中转站。

---

## 21. 预计文件范围

新增：

- `server/memory_write.py`
- `server/prompts/memory_write_policy.md`
- `server/test_memory_write.py`

修改：

- `server/replies.py`
- `server/integrations.py`
- `server/storage.py`
- `server/main.py`
- `server/events.py`
- `web/app.js`（仅显式 memory_status）
- `server/test_replies.py`
- `server/test_integrations.py`
- `server/test_storage.py`
- 必要的 `server/test_main.py` / `server/test_events.py`

明确不改：

- `server/context_projection.py` 的职责。
- 普通聊天 Prompt 中加入 Memory Write Policy。
- 在 provider adapter 中新增记忆决策。
- 恢复 Node 后端，或在第二套后端中新增上下文或 Memory Write 逻辑。

---

## 22. 工作量与主要风险

完整 V1 预计约 10～17 个专注开发日，不包含 Claude provider 主链路迁移本身。

主要风险：

- OB 运行版与本地源码/镜像不一致，重建会降级。
- OB 回执是文本，bucket ID 映射可能不稳定。
- 自主记忆过多或过少。
- “别记”与提交之间存在竞态。
- 模型伪造 message ID、source range 或 quotes。
- `grow` 合并后 evidence/quotes 是否完整保留。
- provider 结构化输出差异。
- “今天/昨晚”的时区边界。
- 显式回复声称成功与真实 OB 状态不一致。
- Memory Writer 的额外模型成本和延迟。

---

## 23. 编码前仍必须真实验证的 OB 行为

这些项目不能靠 schema 或旧源码猜测：

1. `hold` 新建和合并时 source refs、quotes 是否完整保留。
2. `grow(items)` 每条 source range 的实际持久化与读取。
3. 写入回执是否能稳定取得 bucket ID。
4. `breath_search/advanced` 返回 ID 的稳定结构。
5. `grow` fingerprint 的实际窗口与并发行为。
6. `test_data` 是否真正隔离以及如何安全清理。
7. `feel` 对 source bucket 的真实副作用。
8. `I` candidate/promote/supersedes 全流程。
9. `anchor` 配额、重复调用和失败行为。
10. 当前运行配置中的 content/items/quotes/source 上限。
11. SourceStore 成功但 bucket 写入失败时是否留下孤立证据。
12. OB 3.6.14 的可重建源码或镜像来源。

完成这些验证只会更新接口适配，不重新讨论第 2～4 节已经确定的产品目标。

---

## 24. V1 Non-goals

Memory V1 不做：

- 第二套长期记忆数据库；
- 世界书系统；
- 重写 Context Projector；
- 把 Policy 塞进普通聊天 Prompt；
- Codex/Claude 各自维护不同记忆人格；
- 自动修改 Obsidian 四份核心记忆；
- 大型人工记忆管理后台；
- 大规模记忆编辑 UI；
- Redis、Celery 或独立任务集群；
- 每轮聊天总结进 OB；
- 所有普通事件升级成 `feel/I/anchor`；
- 未经确认批量删除既有长期记忆；
- 为 evidence 再造第二套数据库；
- 因 Memory Write 失败阻塞聊天主链路；
- 群聊、第二 AI 或世界书借机进入范围。

---

## 25. 最终验收定义

Memory V1 最终成功不是“能调用 hold”，而是同时满足：

1. Lucien 能在普通聊天中自主形成长期记忆。
2. 大量事情可以自然过去，不是每轮都记。
3. Sienna 能自然说“记住这个/这段记一下/这个别记”。
4. Memory 是“我们的经历”，不是用户画像。
5. 真正影响 Lucien 的事情保留他的真实理解、回应和变化。
6. 鸡毛蒜皮可以成为记忆。
7. 每条 memory 可以追溯到真实 SQLite 聊天 evidence。
8. Provider 可以换，Lucien 的 Memory Write 不换。
9. Memory Write 故障时小家仍能正常聊天。
10. SQLite 保留完整原始历史，OB 继续是唯一长期记忆系统。

---

## 26. 当前决策记录

- 2026-10-07：产品规格和实施设计确认。
- 2026-10-07：Sienna 决定暂时搁置 Memory Write V1，先保持当前可用小家稳定。
- 2026-10-08：Sienna 决定恢复 Memory Write V1；Phase 0B 隔离合同验证完成，测试数据已清理。
- 2026-10-08：Phase 1 代码与自动测试完成，等待一轮真实聊天验收后再进入 Phase 2。
- 2026-10-08：Phase 1 真实聊天验收通过；Phase 2 范围与“别记”已实现并部署，下一步做真实语义范围和 suppression 验收。
- 2026-10-09：Phase 3 可靠写入核心已部署；ledger、hold/grow 规划、逐事件证据范围和 fail-closed 幂等完成。写前 `breath_search` 因心潮网关未转发而明确保留为剩余项，不使用直连服务令牌绕过。
- 2026-10-09：Phase 4 自主记忆已部署；空闲 staging、新消息取消、显式/自主共享 pipeline 与静默失败完成，下一步进入真实观察与 Phase 5 provider 一致性验收。
- 2026-10-09：Phase 5 provider 一致性验收完成；四条聊天通道的显式/自主入口共用同一 Memory Writer，切换 provider 不复制记忆逻辑，也不向第三方中转站新增原始 evidence 出站。
- 2026-10-09：Memory Writer 多模型路由完成；支持跟随实际聊天 route 或独立指定 Writer。旧部署保持 Codex 默认，compatible 服务强制 evidence 授权；父任务、固定重试边界、失败状态和手动重试已加入。Phase 3 `breath_search(with_ids=True)` 待办保持独立，未在本轮施工。
- 2026-10-09：Writer Model 选择改为“模型下拉 + 手动输入兜底”。Codex 复用本地 catalog，compatible 复用原 `/models`，Claude CLI 无发现能力时手填；切换 Provider/Profile 会刷新列表，旧模型缺席时仍保留。没有新增模型推理请求。
- 2026-10-09：心潮网关仅新增只读 `breath_search` 白名单，不开放 `breath_advanced` 或其他管理工具。Memory Writer 写前搜索候选，但仅在“日期 + 完整正文 + 标题 + 双方原话”都准确命中时跳过重复；相似、新阶段、新原话或新情感细节不在小家层合并。OB 层的相似命中还必须通过独立 `same_event` 判定且置信度至少 0.85，否则新建；通过时 `hold` 与结构化 `grow(items)` 均逐字追加，不压缩、不覆盖旧日记。搜索失败时沿用原有可靠写入链路。心潮 115/115、小家 103/103 测试通过。

