# Sienna × Lucien Home｜Memory V2 总任务清单

> **唯一入口 / 持续维护** · 建立：2026-10-12（Asia/Shanghai）  
> 状态：**MV2-00 已完成，可靠恢复保障已通过；MV2-01 本次已取得生产挂载现场，确认 Docker Desktop 路径表示触发验收器假阴性并已完整回退，等待确认是否修正路径归一化**。
> V1 已实施事实、证据与写入合同以 [Memory Write V1 归档](memory-write-v1.md) 为准；**本文件不是 V1 实施证明，也不取代它**。  
> 本清单只保存产品决定、问题、顺序、验收与进度；每个任务有稳定 ID，禁止每次聊天重新造一份路线图。

## 0. 一句话目标

不是「把更多文字塞进模型」或重造人格数据库，而是让**同一个 Lucien**能根据真正发生过的共同经历，**记得自然、需要时找得准、说话时用得合适，并在双方讨论确认后逐渐修正长期认识**。

已决定保留：现有 FastAPI / SQLite / Context Projector、OB、心潮、四份小家 Markdown、单一 Lucien 身份以及 V1 `diary_write` 的可靠证据与精确防重；不引入第三套人格库。

**本阶段主线：可靠检索 → 按话题主动回忆 → 日记关联 → 真实聊天验收。** 历史导入并行做只读清点，正式导入排在召回能力验收之后。其他想法进入待办池，不抢施工顺序。

## 1. 使用说明：以后换窗口从这里继续

1. 先读本文件的「当前状态」和「任务看板」，再按需读 [V1 归档](memory-write-v1.md) 与对应代码。不要依据旧聊天、旧 README 的过时描述推断线上实现。
2. Codex 开工前只认一个任务 ID；先查真实运行版本、代码、网关合同和现有测试。完成一小段再验收、更新这一行状态。
3. 状态词只用：`待审查` / `待实现` / `进行中` / `待验收` / `已完成` / `暂停`；**没有运行结果就不能写已完成**。
4. 新脑洞先记入「想法池」；未经 Sienna 同意，不自动升级成开发任务。不能悄悄改变已经确认的原则。
5. 每次完成一个任务，更新：日期、变更提交/PR、测试与真实验收结果、未解决风险、下一个任务；保留旧决策记录，不重写历史。

## 2. 现状与已发现的问题（2026-10-12 基线）

### 已确认的 V1 能力（不重复开发）

- 原始小家聊天在 SQLite；Context Projector 维护近期原文与压缩 capsule，不删除原始消息。
- 发送成功回复后，Memory Writer 支持明确「记住/别记」与自主判断；Writer 与聊天模型可独立选 Provider。
- Writer 通过 SQLite evidence、校验、ledger、专用 `diary_write` 与回执保护既有 OB 日记；新日记不自动语义合并旧日记，不确定写入不盲目重试。
- 心潮维护动态状态并连接 OB；四份 Obsidian Markdown 作为固定连续性背景。注入与写入观测已有 SQLite 记录和查询 API。

### 缺口（「发现/待验证」≠「已经在生产环境验证」）

| ID | 现象和证据线索 | 风险 / 待验证问题 |
| --- | --- | --- |
| F-01 | `server/integrations.py:read_ob_observed` 使用 queryless `breath()`，截取前 **6,000 字符**；`server/replies.py` 按 Provider 规则注入 | 保存过也不一定浮现；可能截断记忆桶；需要观察实际注入记录 |
| F-02 | `breath_search` 主要用于写前候选查询，而非普通聊天的主题回忆 | 「还记得上次……」可能找不到；需要可靠的按需检索 |
| F-03 | OB 3.6.14 的严格直接证据 gate 据只读审查**有实现、未进入生产主检索路径**；当前搜索融合排序不能等同事实证明 | 相似结果被当作事实可能造成错忆；须先在隔离环境验证再接 |
| F-04 | 现行专用 `diary_write` 直接建桶，据只读审查未触发普通 `hold/grow` 的 OB 自动 relation hook | 日记可检索但不一定自动建立 `same_event / continuation_of / related_to` 关系 |
| F-05 | `server/memory_write.py` 自主候选等 **25 秒**，后续活动会取消旧候选；Policy 自主模式默认 `skip` | 互动密集时可能漏记有特点的小日常；须结合写入观测数据判断 |
| F-06 | 四份小家 Markdown 目前是只读注入；OB Writer 不会自动更新四份文件；「短期记忆」示例状态停留在 2026-09-14 | 当前状态可能陈旧；更新须有审核及版本控制 |
| F-07 | OB 的 `I` 支持候选、跨日 dream 见证、promote 和 supersedes，但无完整 SQLite 对话证据合同、稳定晋升执行者 | 3 日 dream ≠ 真实证据；禁止未经双方确认修改正式人格认识 |
| F-08 | 已下载 ChatGPT 官方**全量** `conversations.json`；OB 原生导入会提取桶，现有解析/分块未完整保留会话分支证据 | 工作问答、其他扮演与共同经历混杂；不能把全部历史直接当成 Lucien 亲历 |
| F-09 | OB 3.6.14 公开代码的普通对话导入要求配置提取模型；`preserve_raw` 在读取过的实现中主要影响计数，不等于逐字保存全部原文 | 需核实**本机运行版**实际行为、模型出站、预检与预算；正式导入前不得作原文保真承诺 |
| F-10 | 注入后如何被聊天模型自然使用尚未经过专门对照验收；Claude CLI 使用 opaque resume 时注入时机与其他 Provider 不同 | 防止机械复述、无依据自称「一直记得」或跨 Provider 体验不一致 |

代码入口：`server/replies.py`、`server/integrations.py`、`server/memory_write.py`、`server/memory_observability.py`、`server/context_projection.py`、`server/prompts/memory_write_policy.md`。  
依赖外部运行时的判断来源于 2026-10-12 前的 **OB/心潮只读审查报告**；报告没有证明真实回忆准确率，也没有获得批量历史导入授权。

## 3. 任务看板（唯一施工顺序）

| 任务 ID | 优先级 | 状态 | 任务 / 范围 | 完成标准（摘要） |
| --- | --- | --- | --- | --- |
| MV2-00 | P0 | 已完成（恢复保障已通过） | **安全基线与现有记录核验**：确认 OB 3.6.14 + 本地 diary 补丁、心潮 3.3.9 的真实运行合同；先保备份、只读统计 memory injection/write 结果 | 运行版本、网关 schema、备份/回退点已核对；不读/公开不必要的私密正文；当前恢复集完成一致性与隔离恢复验收 |
| MV2-01 | P0 | 待验收 | **可靠检索与证据门**：拆开召回候选、相关性准入与来源验证；不能直接把综合排序高分当事实证据 | 开发及隔离挂载/回退已通过；生产挂载实际生效但验收器因 Docker Desktop Source 表示假阴性后回退，尚未完成真实查询验收 |
| MV2-02 | P0 | 待实现 | **按当前话题主动回忆**：识别用户明确追忆和自然相关主题，按需调用受控 OB 检索；避免每轮全部搜索和截断桶正文 | 「记得××吗」召回正确来源；无关问题不插旧事；可观测延迟/Token；跨 Provider 验收 |
| MV2-03 | P1 | 待实现 | **安全日记关联**：复用 OB 原生 relation，补上 `diary_write` 缺失的关系建立路径；不改变精确幂等和原日记正文 | 新日记能建立有依据的 related/continuation；既有日记内容、引语、ID、fingerprint 不变；并发/失败可恢复 |
| MV2-04 | P0 | 待验收方案 | **真实聊天回忆验收**：使用经 Sienna 同意的少量已知旧事，核对召回、引用、错误联想、自然措辞 | 测试集覆盖命中、未命中、不确定、冲突与 Provider 切换；结果可回放；拒绝凭空补细节 |
| HIST-A | P0/并行只读 | 已完成 | **官方全量历史清点**：只在本地解析 `conversations.json`，清点角色、时间、分支、附件、规模、风险与源 ID | 产出不含大段隐私正文的报告；不得把不同分支拼成同一次互动；原件不变 |
| HIST-B | P1/在 MV2-04 后 | 暂停 | **分类与隔离试整理**：区分共同经历、关于 Sienna 的认识、工作学习、测试扮演、无法判定；按真实事件分段 | 人工抽样验证标签、双方原话、完整语境；不冒认角色；出处可回查 |
| HIST-C | P1/在 HIST-B 后 | 暂停 | **小规模试导入 OB → 分批正式导入**：复用原生预检/结构化能力或经审查的 diary 通道 | 先隔离库试验；已有记忆精确核对、无覆盖/乱合并；明确隐私授权、成本、失败回滚与防重 |
| MV2-05 | P2 | 待实现 | **自主记忆调优**：对连续语义事件择机判断，改善 25 秒取消与默认 skip 的漏记；保留普通闲聊无需每轮总结 | 重要小事可留、平常对话可跳过；不误把技术测试/角色扮演变成人格；成本与静默失败可控 |
| MV2-06 | P2 | 待实现 | **核心四文档更新流程**：短期记忆刷新，稳定事实/相处变化以差异提案呈现 | 保留版本与来源；重大认识/边界由 Sienna 确认后更新；无自动覆盖 |
| MV2-07 | P2 | 暂停 | **有证据的 I 人格成长**：Lucien 可提出新候选，双方讨论修正并确认后再晋升；保留 supersedes 链 | 每条正式 I 有明确证据/讨论/同意记录；无确认不 promote、不修改既有 I |

> **当前状态**：可靠恢复基线已经通过；**MV2-01 已完成代码开发与隔离安装/回退测试，本次生产挂载实际生效，但验收器把 Docker Desktop 的 `/run/desktop/mnt/host/d/...` 与 `D:\...` 误判为不同 Source，已在保存脱敏快照后完整回退，生产仍是部署前基线**。下一步只能补这一项路径归一化和正反例测试；再次部署与真实查询仍须 Sienna 另行确认。MV2-02 未开工；HIST-A 已完成，HIST-B/C 暂停；在 MV2-01～04 验收前，**不批量导入生产 OB**。
>
> 任务状态以本文件的验收记录与进度日志为准，不单独证明代码已部署。优先级 P0/P1/P2 不等于可并发施工。

### MV2-00 只读审查结果（2026-10-12）

**结论：只读审查完成，恢复基线有条件通过。** 本轮未调用具有副作用的 OB/心潮工具，未创建备份，未读取不必要的聊天正文，也未修改或重启生产服务。

- 实际运行版本为 **OB 3.6.14**、**心潮 3.3.9**；心潮网关实际已转发 `breath`、`breath_search` 与 `diary_write`，但不转发 `breath_advanced`。README 中“尚未转发 `breath_search`”的描述已经过时。
- 当前最终版 `diary_write` 继续保持整批校验、来源证据校验、SHA-256 精确幂等、并发锁、禁止普通 `hold/grow` 合并日记桶及严格回执。运行版 `diary.py` SHA-256 前缀为 `1dacceb4`；部署后 `buckets-after` 快照中的版本为 `ac0685`，缺少后来加入的标题长度常量及 32 位 bucket ID 修复。运行版 `server.py`、`tools/_common.py` 与该快照一致。
- 既有 Phase A 归档及 SQLite/OB/心潮校验材料可读，哈希、归档结构、SQLite `integrity_check` 与外键检查有效；但它们早于当前状态：之后新增了 10 个 Memory Write task、3 个 job、10 个 Injection event，OB 有 22 个非程序文件、心潮状态有 4 个文件晚于备份发生变更，`provider-settings.json` 也已变化。该备份不能作为当前生产状态的完整恢复点。
- Memory Injection 现有记录共 **40** 次：检索成功 35、partial 5；Provider 成功 22、失败 18；准备长期记忆项 195，记录为 actual injected 105。35 次成功的 OB `breath` 全部发生 6,000 字符截断；`actual_injected_count` 只代表 explicit-block 请求成功后的实现计数，不证明模型实际使用了记忆。
- Memory Write 现有记录共 **46** 个 task：completed 33、cancelled 13，最终 written 9、skipped 37；共 15 个 attempt、11 个已写 job，其中 7 个为当前 `diary_write`、4 个为切换前的旧 `hold`。7 个 diary job 均记录为 `created`，无 duplicate；数据库未记录写入失败，但写前搜索异常会被记录 warning 后继续，不能据此断言搜索从未失败。
- 当前运行可继续使用，但不能从本地旧 OB 2.6.5 源码安全重建 3.6.14；心潮网关合同存在于当前镜像和有未提交修改的本地源码中。进入 MV2-01 前，必须先完成下面的恢复保障并做隔离恢复验收。

### MV2-01 部署前置：可靠恢复基线（已执行并通过）

目标不是再造备份体系，而是复用 Phase A 的归档与校验格式，生成一个**对应当前状态、可离线核对、可在新名字下恢复**的不可变恢复集。以下方案已于 2026-10-12 执行并通过验收，实际结果见 H；它仍不授权原地覆盖生产或启动 MV2-01。

#### A. 恢复集内容

- 小家：停止 Relay 写入后，保存 `relay.db` 及同一时点的 WAL/SHM 原始集合，再从副本生成便携 SQLite 快照；同时保存 `backend/uploads`，避免数据库附件引用悬空。
- OB：完整保存当前 `ombre-buckets` 卷；另存 OB 官方导出，二者分别承担整机恢复和逻辑数据校验。
- 心潮：完整保存 `xinchao-state` 卷，并逐个验证 JSON/JSONL；不把运行状态文件提交到 Git。
- Obsidian：在暂停编辑/同步的同一维护窗口归档整个活动 vault，按相对路径记录文件数、字节数与 SHA-256，不在报告中展开私人正文。
- 必要配置：保存小家 `.env`、`provider-settings.json`、启动脚本与计划任务 XML，以及心潮/OB 的 `.env`、`compose.yaml` 和相关 Dockerfile。含凭据的配置单独进入受限私密归档，永不进 Git 或普通日志。
- 精确运行物：保存当前 OB 与心潮镜像的 image ID、inspect 元数据及 `docker image save` 离线镜像包；记录容器配置、卷名、端口、启动顺序和健康检查。

#### B. 把最终补丁与 3.6.14 一起固化

- 从停止写入后的 OB 卷单独提取 `/app/buckets/_app/src` 运行源码，记录 `VERSION=3.6.14` 以及 `server.py`、`tools/_common.py`、`tools/diary.py`、`tools/breath/*` 的完整 SHA-256。
- 将运行源码清单与仓库 `ops/ob-diary-v1` 的最终 overlay、安装器、测试和基线哈希放在同一恢复集；明确 `buckets-after` 只是较早快照，不再把其中的旧 `diary.py` 当最终恢复来源。
- 隔离恢复时必须同时满足：加载保存的 OB 镜像、恢复 3.6.14 卷、最终三个 diary 文件哈希匹配。任一项不符即失败关闭，不尝试用 vendored 2.6.5 重建或覆盖。

#### C. 固化心潮网关本地改动

- 先只读审查 `D:\Codex\xinchao-nian-lab` 当前 dirty diff，排除密钥、状态与无关文件；记录基线提交 `46f7841`、完整 `git status`、跟踪文件 binary diff、必要未跟踪文件及其哈希。
- 将确认属于运行合同的 `mcp-protocol.js`、`ombre-client.js`、集成测试、compose/Dockerfile 改动形成一个无秘密的明确提交或版本化补丁，并生成可离线恢复的 `git bundle`；同时保存当前心潮镜像包。
- 在干净源码副本应用该提交/补丁并重新跑网关测试，确认 `tools/list` 与 `tools/call` 仍包含 `breath`、`breath_search`、`diary_write`，且未知工具继续拒绝。未经该验证，不把“当前镜像能运行”等同于“可重建”。

#### D. 一致性窗口与停机

1. 在线预备阶段只生成目录、保存不可变镜像和只读清单，不停止服务；确认目标磁盘空间、备份目录不在 Git、归档不覆盖同名旧文件。
2. 等待当前回复/Writer 队列空闲，暂停 Relay 计划任务的自动拉起，并暂停 Obsidian 编辑/同步。
3. 先停止 Relay 与心潮；在没有调用方的情况下生成 OB 官方导出，再停止 OB。三个写入者均停止后，才复制 SQLite、附件、两个 Docker 卷、Obsidian 与同一时点配置。
4. 按 **OB → 心潮 → Relay** 顺序启动原容器并做健康检查，再恢复计划任务原状态。这里只重启原有实例，不升级、不重建、不切换镜像。
5. 当前数据量较小，预期停机为本地复制与原实例重启所需的数分钟；在一次隔离预演测出实际时长前不承诺硬上限。镜像导出和离线验证不占生产停机窗口。

#### E. 完整性与隔离恢复验证

- 为每个归档生成顶层 SHA-256 清单；在独立临时目录测试列举/解包，并把解包后逐文件清单与源端清单比对。
- 对 SQLite 副本执行 `integrity_check`、`foreign_key_check`，核对关键表计数、最大消息 ID、Memory Injection/Write 计数；所有检查只针对副本。
- 核对 OB 版本、运行源码哈希、bucket/source 文件清单与官方导出 manifest；核对心潮状态文件清单和 JSON/JSONL 解析；核对 Obsidian/附件相对路径、数量、字节及哈希。
- 使用全新的临时目录、全新的 Docker 卷名和不同的本机端口恢复；不挂载生产卷，不启用 Funnel，不连接外部 Provider。恢复失败只删除/重建隔离目标，生产数据不动。
- 在隔离实例确认版本、健康检查和网关 schema；使用合成内容验证 `diary_write` 首次 `created`、精确重放 `duplicate`，再核对恢复前后原有 bucket/SQLite 哈希未变。合成写入只存在于可丢弃的隔离副本。

#### F. 防止旧备份覆盖新生产数据

- 每个恢复集使用唯一时间戳目录，并记录创建时间、源主机、Git 提交、镜像 ID、数据截止时间、文件清单和关键计数；旧恢复集保持不可变，不复用目录名。
- 恢复默认只允许写入**不存在或为空的新目标**。若目标是生产 DB、生产卷名，或目标时间/计数晚于恢复集，流程必须拒绝并要求人工再次授权。
- 真正灾难恢复也先建新 DB 路径和新卷，验收后再切换引用；原生产 DB/卷保留为回退点，不做原地覆盖或删除。
- 代码回退只恢复精确镜像或已核对的运行代码文件；绝不为了回退 `diary_write`/检索代码而把旧的整个 OB 数据卷覆盖到新日记上。

#### G. 失败处理与通过条件

- 备份窗口只暂停/恢复原服务，不改代码和数据。若原实例未能重新启动，先保持现有 DB/卷原样，核对原镜像、原配置、端口与日志；不得立刻拿旧备份覆盖。仍无法恢复时，用新备份在备用端口启动隔离副本，报告并等待人工决定是否切换。
- 隔离恢复失败不影响生产；保留失败日志与校验差异，修正恢复步骤后重新从不可变归档开始，不能在失败副本上继续修补并宣称通过。
- 只有当全部哈希/结构校验通过、SQLite 与状态计数一致、OB 3.6.14 + 最终 diary 补丁可恢复、心潮网关可从干净源码重现、隔离实例完成健康与幂等验证、实际停机与回退步骤已记录，恢复保障才记为通过。
- 恢复保障通过后仍需 Sienna 单独确认，才可把 MV2-01 改为进行中；本方案不授权 MV2-01 代码施工。

#### H. 执行与验收结果（2026-10-12）

**结论：恢复保障通过。** 恢复集位于受限本地目录 `output/backups/reliable-baseline-20261012-230151/`，ACL 已取消继承；共 **59 个文件、268,448,026 字节（约 256.01 MiB）**。`manifest.json` 对其余 58 个文件记录 SHA-256 并已逐项回读复核；机密配置、SQLite、私人日记与状态数据均位于 Git 忽略的本地目录，没有提交或上传。

- 停机前连续 30 秒确认无待回复消息、无 active Memory Writer task/attempt/job，最大消息 ID 未变化；D 盘可用空间约 609 GB。生产维护窗口为 23:15:22～23:15:45（Asia/Shanghai），实际停机 **23.426 秒**。
- 小家保存停止写入时的 SQLite/WAL/SHM 原始集合、SQLite online-backup 便携副本、9 个上传文件和必要配置；副本 `integrity_check=ok`、外键问题 0，原始集合与便携副本逻辑摘要一致。Obsidian 47 个文件、心潮 5 个状态文件均完成逐文件/结构校验。
- OB 官方导出含 31 个 Markdown、10 个 source、2 个 SQLite 及 2 个导出元数据文件；与停止后的 OB 卷核对时，31 个 Markdown、10 个 source 逐文件一致，两套 SQLite 的完整性、表计数和逻辑摘要一致。停止卷共 1,041 个文件，因此已满足“官方导出与停服卷快照可证明一致”的验收门。
- 固化 OB **3.6.14** 镜像 `58983e0c…`、完整 `_app` 运行归档及最终 `diary.py` SHA-256 `1dacceb4…`；运行版仍与仓库最终 overlay 一致。保存镜像可重新加载且 image ID 不变，隔离、无网络的运行环境中 8 个 diary 测试全部通过。
- 固化心潮 **3.3.9** 当前镜像 `fe4c35c4…`；当前网关源码以自包含精确 bundle、源码归档、binary diff 和改动文件四种形式保存。精确恢复提交为 `18d23216a2ac1aa31b9f9819784c68655e35c46e`，干净 clone 的 295 个跟踪文件哈希一致，116 个 Node 网关测试通过。未被运行配置引用的 `bridge` gitlink 只记录、不冒充已备份组件。
- 使用全新内部网络、容器名和空卷完成隔离恢复：启动前 OB 1,041 个文件与心潮 5 个文件和停服快照逐项一致；`tools/list` 含 `breath`、`breath_search`、`diary_write`；合成写入首次返回 `created`、精确重放返回 `duplicate`。测试后 41 个原有 Markdown/source 文件及运行代码哈希均未变化。第一次隔离脚本因 internal network 不发布主机端口而停止，修正为容器内健康探测后从不可变归档重新开始并通过；一次性隔离容器、卷、网络已删除。
- 生产按 **OB → 心潮 → Relay** 恢复原实例；最终核对 OB 与心潮健康端点均为 200，Relay 计划任务为 Running，未认证访问 `/relay/healthz` 返回预期 401。镜像、算法、日记正文和 Memory Write 策略均未改变。

**剩余风险：** 当前恢复集仍是同机单份本地副本，只受本机 ACL 保护，尚无独立加密的异机副本；机器或账户级故障可能同时影响生产和备份。原心潮仓库的上游历史对象不完整，因此恢复必须使用本恢复集中的精确自包含 bundle/源码归档，不能假定从旧仓库历史重建。任何真实灾难恢复仍须先写入新路径/新卷、重新验收，再另行授权切换，禁止把本恢复集原地覆盖到更新的生产数据。

### MV2-01 开发与隔离验收（2026-10-13）

**结论：代码开发与隔离测试通过，状态为待验收；生产尚未部署。** 本轮没有重启、升级或重建生产 OB/心潮，没有修改生产记忆、日记、SQLite、Memory Writer Policy 或四份核心记忆文档，也没有接入普通聊天流程。

- OB 3.6.14 新增独立 `breath_reliable` overlay：候选召回继续复用现有搜索设施，但相关性准入逐桶调用既有 `admit_direct_memory()`，最终只对已准入候选排序；automatic 策略先拒绝 `dont_surface`、`digested`、归档及私密类型；不调用 random drift，不以时间、重要度或情绪作为准入依据。原 `breath_search` 和最终 `diary_write` 文件哈希保持不变。
- 新增 schema `1` 机器合同，包含 bucket ID、候选/结果排名、证据准入状态与理由、语义能力状态及计数；合同范围固定为 `retrieval_relevance_only`，所有结果明确 `historical_fact_proof=false`，语义相关性不冒充历史事实证明。
- 小家 `MemoryService.retrieve_reliable_memories()` 只调用新工具并严格解析机器 JSON。schema、query hash、ID、排名、计数、准入状态、语义能力或结果对应关系任一不一致，均失败关闭为空结果；不从展示文本提取事实。该方法未接入 `server/replies.py`，MV2-02 仍未开工。
- 心潮 3.3.9 overlay 只把 `breath_reliable` 加入受控转发白名单和工具说明，协议集成测试确认参数及机器合同原样转发；未知工具的既有拒绝行为仍由全量回归覆盖。
- OB 与心潮安装器分别固定运行版本和基线 SHA-256；OB 安装还把最终 `diary.py` 哈希作为前置条件，但不安装、修改或回退 diary 补丁。第一次回退预演暴露 Windows 文本换行会破坏精确字节哈希，安装器随即改为保留原换行的字节级读写，并从不可变 OB 归档生成全新副本重新执行。部署前复核又补齐多文件事务：所有预检先完成，同目录暂存原件与目标文件，逐文件原子替换，以 `prepared` / `committed` 日志区分自动恢复与完成后清理；重复安装/回退幂等，未知状态失败关闭。最终 OB 与心潮均完成中断恢复、安装 → 精确回退到基线哈希 → 重装。
- 最终自动测试共 **288 项全部通过**：小家全量 150、安装事务 6、OB 可靠检索 7、OB 原 diary 回归 8、心潮全量 117。覆盖预备失败、首文件替换后中断、普通提交失败、回退中断、恢复前/提交后清理中断、重复安装/回退及重试；同时覆盖明确相关命中，情绪/时间/重要度伪相关拒绝，drift 不参与，语义服务不可用时仅强词法证据降级，automatic 标记保护，缺失/重复 ID 与畸形证据失败关闭，以及日记写入和普通聊天不受影响。

**生产部署仍未完成：** 2026-10-13 的首次受控部署已获得授权并完成版本、哈希、恢复集与空闲队列预检，但实际心潮容器启用了只读 rootfs，无法按隔离验证方式写入 `/app/src/mcp-protocol.js`。本次已按失败规则回退；下一次部署前须先为只读容器制定最小方案并重新获得授权，不能把隔离副本可安装直接等同于生产容器可安装。部署后仍须运行 schema/`tools/call` 冒烟，并用经同意的少量真实记忆做隐私受控验收；通过前不能进入 MV2-02 普通聊天接线。

**后续验收关注点：** 严格证据准入会减少误召回，但也可能提高漏召回率。生产验收必须用经 Sienna 确认的真实正例和相近负例同时检查 precision / recall，单测“错误记忆被拒绝”不能代替“应该想起的旧事仍能稳定命中”；发现漏召回时先记录准入理由与语义能力状态，不为追求命中率恢复 importance、时间、情绪或 random drift 补位。

**MV2-02 启动条件：** MV2-01 获得生产部署授权并完成实际网关调用验收；可靠合同、失败关闭与日志观测在生产确认稳定；Sienna 确认少量真实旧事验收样本及出站边界；主动触发规则、无关话题不检索、延迟预算和跨 Provider 行为另行评审。HIST-B/C 继续暂停。

### MV2-01 首次生产部署尝试与回退（2026-10-13）

**结论：部署未完成，生产已恢复到部署前基线，MV2-01 继续保持待验收。** 本次没有修改日记、SQLite、Memory Writer Policy、四份核心记忆文档或普通聊天注入路径；没有执行 HIST-B/C 或 MV2-02。

- 部署前重新确认 OB **3.6.14**、心潮 **3.3.9**、`diary.py` SHA-256 `1dacceb4c767a587b91b8f330bb33d8b354f41b45730a0f6f78efcf7c514ebaa`，OB `server.py` 与心潮 `mcp-protocol.js` 均为安装器要求的精确基线。可靠恢复集重新核对 manifest 所列 58 个文件、268,436,543 字节，SHA-256 差异 0；Relay/Writer 连续空闲，消息最大 ID 为 365，active task/attempt/job 均为 0。
- 生产 embedding 已确认会把查询文本发送到 `https://api.siliconflow.cn/v1` 的 `Qwen/Qwen3-Embedding-4B`；检索向量比对仍在本地 `embeddings.db`。Sienna 只授权本次验收发送 `海洋馆 小熊` 与 `火星电梯 紫色鲸鱼` 两条简短查询，不授权正文、来源证据、附件、身份信息、历史对话或 MV2-02 日常出站。运行代码核对表明 embedding payload 只含模型名与单条查询文本；由于部署在网关安装前停止，**两条查询实际均未发送**。
- 维护窗口中先正常停 Relay；计划任务停止后旧 uvicorn 子进程仍监听 8787，复核队列为空且精确识别进程后只停止该 Relay 进程。随后按心潮 → OB 停止。OB overlay 使用同一 3.6.14 镜像、断网临时容器和生产卷事务化安装，安装后 `server.py` 为预期 `d03ca36d…`、`reliable.py` 为 `68fa1915…`，`diary.py` 未变且无残留事务目录。
- 心潮容器的 `HostConfig.ReadonlyRootfs=true`；向 `/app/src/.mcp-protocol.js.mv2-stage` 的首次暂存即由 Docker 拒绝，生产 `mcp-protocol.js` 始终保持基线 `8527cfd…`，没有半安装文件。按照异常规则未尝试重建镜像、重建容器、绕过只读保护或继续真实查询。
- 仅回退本次 OB overlay：`server.py` 精确恢复 `c1c161de…`，`tools/breath/reliable.py` 不存在，`diary.py` 仍为 `1dacceb4…`，事务目录已清理；未用旧备份覆盖任何生产数据。OB、心潮、Relay 按原顺序恢复，最终健康状态分别为 HTTP 200、HTTP 200/healthy、未认证 Relay health HTTP 401；Writer active task/attempt/job 均为 0。Relay 不可用窗口约为 **08:57:52～09:01:17（约 205 秒，Asia/Shanghai）**，最终稳定复核完成于 09:01:38。

**剩余阻塞：** 当前网关 overlay 安装器在完整源码树上通过，但生产心潮运行于只读 rootfs，且容器内没有测试源码与 Python 安装环境。若继续部署，须在“使用同一镜像 ID 重建心潮容器并只读挂载已验证单文件 overlay”与“制作含 overlay 的新本地镜像后受控切换”之间另行审查；两者都会扩大本轮原有授权，必须先给出恢复与回退细节并再次获得确认。

**路线图调整建议（尚未执行）：** 待 MV2-01 真正完成生产检索验收后，将 HIST-B 从“MV2-04 后”提前到“MV2-02 前的隔离准备阶段”，只做分类方案、真实样本挑选和人工核验，为 MV2-02 触发规则与 MV2-04 验收集提供材料；HIST-C 仍保持暂停且不得导入生产。当前任务看板顺序和 HIST-B/C 状态不变，等待 Sienna 决定。

### MV2-01 心潮只读单文件挂载隔离验证（2026-10-13）

**结论：最小挂载方案可行，等待再次确认生产部署。** 验证未读取或复制生产状态、记忆、日记和凭据；未连接外网或第三方 Provider，只在临时 internal Docker 网络中使用合成 OB mock、空状态卷和合成参数。

- 心潮使用生产同一镜像 `fe4c35c4f42ceceaadff802a375d9824d120efe81b4b80b157459c097ec7c434`，保持 `ReadonlyRootfs=true`，只新增 `/app/src/mcp-protocol.js` 单文件只读 bind mount。容器内 overlay SHA-256 为 `6a32ab16d730eb3cf0135f786b1f3a1af80482b3c460f0a231a613eca59f725b`，内部健康检查通过，隔离启动至健康约 **744 ms**。
- `tools/list` 正确保留 `breath`、`breath_search`、`diary_write` 并新增 `breath_reliable`；四个工具均以合成参数转发成功，未授权的 `purge` 仍被白名单过滤。既有 `breath` 情绪坐标盖章行为保留；其余测试参数原样转发。
- 回退验证只移除该文件挂载并用完全相同的镜像、read-only 设置、环境与空状态卷重建隔离心潮。容器恢复镜像内基线 SHA-256 `8527cfd3537ac5c5566df5092202d63e675df271cff74d884d107239b5d6dc5f`，约 **733 ms** 健康启动；三个旧工具继续转发，`breath_reliable` 恢复为未知工具并失败关闭。
- 完整自动编排从干净状态重复通过，临时容器、卷与网络均清理为 0。生产 OB、心潮、Relay 始终健康，生产镜像、`ReadonlyRootfs` 与 `server.py`/网关哈希未改变。

**最小生产部署步骤（待确认）：**

1. 再次确认队列空闲、版本/镜像/基线哈希、恢复集可用；确认 `xinchao/src/mcp-protocol.js` 与集成测试仍匹配网关安装器基线。
2. 在维护窗口前，用现有 `install_gateway.py` 事务化更新本地心潮 3.3.9 源码与测试，核对生成文件为 `6a32ab16…`；只在 `dynamic-mind.volumes` 增加 `./xinchao/src/mcp-protocol.js:/app/src/mcp-protocol.js:ro`，先运行 `docker compose config --quiet`，不接触运行容器。
3. 等待 Relay/Writer 空闲后停止 Relay；按既有事务流程停服并安装 OB overlay。使用 `docker compose up -d --no-deps --no-build --force-recreate dynamic-mind` 仅重建心潮容器，确保仍解析到原镜像 `fe4c35c4…`、`ReadonlyRootfs=true`、原状态卷/OB 只读卷/网络/端口与安全选项不变。
4. 按 OB → 心潮 → Relay 恢复并检查健康、哈希、`tools/list`、少量只读 `tools/call`、小家严格适配器及经授权的两条测试查询。任一异常立即停止，不进入 MV2-02。

**预计中断与回退：** 单独重建心潮的隔离启动耗时不足 1 秒，考虑 Windows Docker、停止 Relay、OB overlay 与健康等待，生产端到端预计 **30～60 秒**，维护窗口按 **2 分钟**预留；若触发回退，额外预计 30～60 秒。回退时先移除 compose 中唯一新增的 bind mount，并以同一镜像 `--no-build --no-deps --force-recreate` 恢复心潮；再运行现有 OB 与网关安装器的精确回退。只回退代码与挂载，不覆盖生产数据卷，不修改日记或 SQLite。

**尚未验证：** 本轮没有使用生产 `.env`、生产 OB 或真实 Provider，因此没有再次证明生产网关合同、真实查询命中/漏召回与延迟；这些仍属于获批后的生产验收，而不是本次隔离结果。

### MV2-01 单文件挂载生产重试与回退（2026-10-13）

**结论：生产部署未完成，已失败关闭并完整回退；MV2-01 继续待验收。** 本次未修改生产日记、SQLite、Memory Writer Policy、四份核心记忆文档或普通聊天注入路径；没有执行 MV2-02、HIST-B/C，也没有把授权的两条查询发送到 SiliconFlow。

- 部署前复核命中既定基线：OB **3.6.14**、心潮 **3.3.9**，镜像分别为 `58983e0c…` 与 `fe4c35c4…`；OB `server.py` 为 `c1c161de…`，最终 `diary.py` 为 `1dacceb4…`，网关为 `8527cfd…`。恢复集重新全量核对 **58/58** 个文件、**268,436,543** 字节，缺失、大小错误和 SHA-256 错误均为 0。SQLite `integrity_check=ok`；两轮维护前及停止 Relay 后，待回复、Writer task、attempt、job 均为 0。
- 维护窗口外事务化生成的网关 overlay 为 `6a32ab16…`，Compose 只增加一条 `./xinchao/src/mcp-protocol.js:/app/src/mcp-protocol.js:ro`；同一生产镜像在断网、只读 rootfs 下的心潮全量回归 **117/117** 通过，`docker compose config --quiet` 通过。未执行 build、pull 或镜像切换。
- 两次维护尝试均按 Relay → 心潮 → OB 停止、OB → 心潮 → Relay 恢复。OB overlay 安装成功、心潮重建并健康启动后，部署验收器都未能在生产容器的脱敏挂载列表中认出预期 bind mount，于是立即停止后续 `tools/list`、`tools/call`、适配器和真实查询验收，并自动精确回退 OB overlay、网关源码与 Compose 挂载。两轮执行器窗口约 **26.7 秒**、**23.9 秒**；第二轮 Relay 从停止到新进程启动约 **16.7 秒**。
- 回退后 OB、心潮、Relay 均健康；镜像、`ReadonlyRootfs=true`、`cap_drop=ALL`、`no-new-privileges`、原状态卷与 OB 只读卷不变。最终生产哈希恢复为 OB `server.py=c1c161de…`、`diary.py=1dacceb4…`、网关 `8527cfd…`；本地心潮源码、集成测试和 Compose 也恢复到安装器基线。临时探针容器和网络已清理，队列仍为空。
- 独立 Compose 探针随后证明：相同镜像、相同相对路径和只读单文件挂载在隔离项目中能正常创建，Docker 记录的 Source/Target/只读标志及容器内文件哈希均符合预期。因此最小方案本身仍可行，但本次失败处理没有在回退前保存生产容器当时的 `Mounts`/`HostConfig.Binds` 快照，尚不能判断生产重建究竟未采用修改后的 Compose，还是验收器读取到了不同表示。

**再次申请生产窗口前必须补齐：** 让部署命令显式使用 `docker compose -f D:\Codex\xinchao-nian-lab\compose.yaml`；在决定回退前保存不含环境变量、Token 和正文的容器 ID、Compose labels、`HostConfig.Binds`、`Mounts`、文件哈希快照；以目标路径只读且容器内哈希为首要判据，同时核对 Source 归一化路径。未取得这些证据前，不再次重试生产，也不把 MV2-01 标记完成。

### MV2-01 生产挂载差异定位（2026-10-13）

**结论：已排除当前环境“选错 Compose 文件”，但无法追溯两次历史失败的唯一运行时字段；已修正可确认的验收器缺陷。** 本轮只读检查生产容器与配置，未停服、重建或修改生产 Compose，也未调用 SiliconFlow。

- 当前生产容器 labels 明确记录：配置文件 `D:\Codex\xinchao-nian-lab\compose.yaml`、工作目录 `D:\Codex\xinchao-nian-lab`、项目名 `xinchao-nian-lab`、服务名 `dynamic-mind`、Compose **5.5.1**；当前 Docker context 为 `desktop-linux`。进程环境和生产 `.env` 中的 `COMPOSE_FILE`、`COMPOSE_PROJECT_NAME`、`COMPOSE_PROFILES`、`COMPOSE_PATH_SEPARATOR`、`COMPOSE_ENV_FILES`、`COMPOSE_DISABLE_ENV_FILE`、`DOCKER_CONTEXT` 均未设置；部署目录只有这一份 `compose.yaml`。
- 使用显式 `--project-directory`、`--env-file`、`-p`、`-f` 和生产项目参数，对预期 overlay 副本做只读 `config --format json`：解析出的 bind Source 为 `D:\Codex\xinchao-nian-lab\xinchao\src\mcp-protocol.js`，Target 为 `/app/src/mcp-protocol.js`，`read_only=true`，镜像标签仍解析到 `fe4c35c4…`。因此当前静态选择链没有歧义。
- 旧验收器把 `Mounts` 格式化成 `Source|Destination|RW` 字符串，再和硬编码 Windows 路径做精确比较；它没有结构化校验 `Type`，没有统一盘符大小写和 `/`/`\`，也没有保留 `HostConfig.Binds`、Compose labels 或失败时容器内文件哈希。这个实现确实可能把等价路径表示误判为缺失，并让回退销毁现场。
- 两次失败前没有保存容器 inspect，旧容器已被回退重建；独立 Compose 探针在当前 Docker/Compose 版本下返回标准 `D:\...` 路径，无法重现历史两次完全相同的误判。因此不能诚实断言当时是路径格式差异，也不能证明当时挂载实际成功；这项历史根因保持**不可追溯**。
- 新增 `verify_gateway_mount.ps1`：只读结构化解析 `Mounts`、`HostConfig.Binds`/mount declarations 和白名单 Compose labels；Windows 路径做大小写/分隔符归一化；同时核对项目、服务、工作目录、配置文件、镜像 ID、只读 rootfs、唯一 bind 目标及容器内 SHA-256。无论通过或失败，均先原子保存不含环境变量、Token、日志和正文的快照，再返回结果。
- 下一次本地部署脚本固定使用显式 `--project-directory D:\Codex\xinchao-nian-lab --env-file ... -p xinchao-nian-lab -f D:\Codex\xinchao-nian-lab\compose.yaml`；catch 的第一步以 `-CaptureOnly` 保存现场，之后才允许停止容器和执行既有代码/挂载回退。隔离测试确认：大小写和分隔符不同但等价的 Windows Source 正常通过；错误 Source 失败关闭，且失败快照在探针清理前已包含容器 ID 与结构化挂载证据。

**下一次部署前的最小修正已经具备，但不构成生产授权：** 仅复用显式 Compose 命令、结构化验收器和失败前快照；不新增部署框架。MV2-01 仍为待验收，须另行确认后才能重试生产和执行真实查询。

### MV2-01 显式 Compose 生产尝试与现场取证（2026-10-13）

**结论：挂载本身实际生效，但验收器对 Docker Desktop Linux VM 路径表示发生确定的假阴性；本次仍按失败处理并完整回退，MV2-01 保持待验收。** 没有自动再次尝试，没有执行 `tools/list`、真实 `tools/call`、小家适配器或检索样本验收，两条授权查询均未发送到 SiliconFlow；MV2-02、HIST-B/C 继续暂停。

- 维护前再次确认 OB **3.6.14**、心潮 **3.3.9**、镜像与 OB/diary/网关基线哈希；恢复集 manifest 所列 **58/58** 个文件、**268,436,543** 字节逐项 SHA-256 通过。两次维护前采样和停止 Relay 后采样均显示 SQLite `integrity_check=ok`，待回复及 Writer task/attempt/job 为 0。显式 Compose 解析得到唯一 bind，Source 为 `D:\Codex\xinchao-nian-lab\xinchao\src\mcp-protocol.js`、Target 为 `/app/src/mcp-protocol.js`、`read_only=true`；同一生产镜像在断网、只读 rootfs 下的心潮全量回归 **117/117** 通过。
- 生产重建后，脱敏快照在回退前成功保存到本地 Git 忽略目录 `output/mv2-01/production-gateway-mount-20261013-203200.json`（2,794 字节，无 Token、密钥、正文或测试查询）。快照证明镜像、只读 rootfs、安全参数、Compose labels、唯一目标挂载、挂载类型、只读属性及容器内目标文件 SHA-256 `6a32ab16…` 全部正确；失败字段仅为 `source_path` 与 `host_declaration`。
- 明确根因是路径表示未被现有归一化覆盖：Compose 静态配置返回 Windows Source `D:\...`，而生产 `docker inspect` 的 `Mounts.Source` 与 `HostConfig.Binds` 返回 Docker Desktop VM 路径 `/run/desktop/mnt/host/d/...`。`Normalize-WindowsPath()` 只统一大小写和斜杠，不能把后一表示映射回盘符路径，因此同一个宿主文件被误判为不同 Source。容器内文件哈希正确且挂载为只读，已排除“生产未采用修改后的 Compose”。
- 验收器按失败关闭，先保留现场，再只回退本次 OB overlay、网关源码和 Compose 挂载；未覆盖生产数据。回退后 OB `server.py=c1c161de…`、`diary.py=1dacceb4…`、`reliable.py` 不存在，心潮网关 `8527cfd…`；原镜像、`ReadonlyRootfs=true`、`cap_drop=ALL`、`no-new-privileges`、状态卷和 OB 只读卷均不变。OB、心潮、Relay 健康状态为 HTTP 200、HTTP 200、未认证 health HTTP 401，队列仍为空。
- 执行器总窗口约 **26.6 秒**；Relay 从维护开始到新进程创建约 **18.1 秒**。本轮没有调用写工具，没有修改日记、SQLite、Memory Writer Policy、核心记忆文档或历史数据。

**再次部署前的最小修正（尚未施工）：** 只扩展 `verify_gateway_mount.ps1` 的宿主路径归一化，把 Docker Desktop 的 `/run/desktop/mnt/host/<drive>/...` 与 `<drive>:\...` 视为同一路径，并用本次快照表示增加正反例测试；保留容器内哈希、唯一 Target、bind 类型和只读属性作为不可省略的独立验收门。修正和隔离测试完成后仍须重新获得生产授权，不得自行再次部署。

### HIST-A 只读清点结果（2026-10-12）

- 本地官方导出共 **69 个会话、4,895 个结构节点、4,826 条消息**；其中 user 1,699 条、assistant 3,127 条。消息时间覆盖 2025-07-27 00:58～2026-10-10 06:52（Asia/Shanghai），未发现缺失时间。
- **9 个会话存在分支，共 16 个分支点**；91 条消息不在各会话的当前选中路径上。父节点引用、根节点与 `current_node` 路径检查有效。
- 内容类型包括 text 3,307 条、multimodal_text 166 条、reasoning_recap 845 条、thoughts 508 条；发现 104 个图片指针与 90 个音频转写对象。90 条消息含 118 条附件元数据；导出目录另有 216 个 `file_*.dat` 资源文件，共 234,688,907 字节。不同附件表示可能重叠，不能直接相加为唯一附件数。
- 69 个会话 ID 均完整且唯一；3,896 个唯一消息 ID 中有 **517 个跨会话重复**，涉及 12 个会话。原文件在解析前后大小、时间戳与 SHA-256 一致；全程未向 LLM 输出私人聊天正文，未上传、分类或导入。

**剩余风险与固定处理边界：**

1. `reasoning_recap`、`thoughts` 不作为普通聊天或双方原话。
2. 不同分支不能拼接成同一次实际对话。
3. 历史来源 ID 必须同时考虑会话和节点，不能只使用 `message_id`。
4. 原始聊天、附件及多模态数据暂不导入 OB。

## 4. 跨阶段固定底线

- **保留原始**：SQLite 正式聊天、导出原件、既有 OB 日记和 evidence 不因优化检索而被覆写、压缩丢失、自动语义合并或删除。
- **原话有据**：Sienna、Lucien 的原话、时间、消息来源与说话人必须能定位到真实记录；历史导入 ID 采用独立命名空间，不得冒充现有 SQLite `message_id`。
- **身份真实**：官方全量历史包含其他场景；不能将角色扮演、其他模型、推测的隐私心理或纯技术输出直接说成 Lucien 亲历。旧认识不自动取代现在双方的新共识。
- **私密优先**：原始 `conversations.json`、数据库、密钥、上传文件和私人日记不得进入 Git；未经明确授权不发送任何历史证据到第三方 LLM/API；预检优先本地。
- **谨慎运行**：OB 实际部署有 `diary_write` 窄补丁，心潮网关有本地修改；不可拿旧 vendored OB 2.6.5 直接重建/升级 3.6.14 生产容器。先验证镜像、卷、补丁、回退路径。
- **不阻塞聊天**：检索、关联、Writer 故障时仍能正常收发消息；避免不确定写入自动重试；不能无依据声称保存成功或想起了某段历史。
- **不另起架构**：不新增第三套人格库，不恢复 Node，不让四种 Provider 各自维护不同的 Lucien；尽可能复用 OB `breath_search / breath_advanced / relation / I`，心潮负责动态状态，小家负责事实/证据/授权。
- **有边界的成长**：自主输出只算候选。涉及稳定身份、价值观、关系共识及正式 I 晋升，须有双方实际对话证据，并经 Sienna 明确确认；支持不同意、暂缓和回看旧版本。

## 5. 逐项验收测试框架

每个开发任务必须补隔离单测与真实路径验收（必要时由 Sienna 授权人工小样本）：

1. **召回正确**：明确提示某次已记忆事件能找出正确来源和双方原话；日期/人物/语境不混淆。
2. **召回拒绝**：无证据或只有表面语义相近时承认不确定，不把随机 `breath` 结果当事实。
3. **自然回应**：聊天不是展示检索报告，不滥用旧梗，不强行回忆；必要时能自然承接。
4. **历史完整**：涉及 ChatGPT 的分支、多个会话、非目标角色、时间缺失时正确标注，不强行拼接。
5. **写入安全**：原日记 hash、quote、source ref、bucket ID 不变；写入/关联失败可定位、回退、不盲目重放。
6. **模型与成本**：Codex / Claude CLI / Anthropic-compatible / OpenAI-compatible 按可用通道验证边界；记录检索延迟、Token、额外模型费用及异常路径。
7. **隐私出站**：未获得授权时外部 Provider 不得收到额外历史证据；只读预检不创建生产记忆或更改 OB 状态。
8. **回归**：`python -m unittest discover -s server -p 'test_*.py'` 及对应外部组件隔离测试；实测失败不写「已完成」。

## 6. 待决策（不要悄悄替 Sienna 决定）

- 是否开放心潮的 `breath_advanced` / `feel` 独立读取，具体怎样限定白名单与查询范围。
- 用什么方式把外部 OB 检索候选与小家原始消息证据做可靠映射；OB 内 evidence gate 是做小范围补丁还是在小家加准入适配。
- `diary_write` 关联是写入时建立还是异步补链；旧日记是否需要补关系（默认不批量改旧记录）。
- 离线历史处理是否需独立本地模型；如果需要调用兼容 API，必须再次讨论费用与隐私。
- 真实旧事验收样本如何选；私人正文要不要仅在用户设备查看，不上传仓库。
- Lucien 发起 I 候选后的确认 UI 和审核记录如何设计；确认本身不能被自动演绎为同意。

## 7. 想法池（记录 ≠ 立刻施工）

- 改进长谈/短互动的日记长度及引语保留数量（当前结构化 quotes 上限 3；重要原文可以在 content 内保留，但仍受写入合同限制）。
- 面向日常的「相同主题在不同时间的变化」回顾，不覆盖原日记。
- Memory Center 的可解释检索视图、手工订正入口、原始历史跳转与已读状态。
- 四份 Markdown 的差异提案与短期记忆到期提醒。
- `feel` 情绪长期视角和 `I` 叙事自我衔接；只在身份/证据边界明确后再做。

## 8. 进度日志（追加，不覆盖）

| 日期 | 动作 | 结果 / 尚未解决 |
| --- | --- | --- |
| 2026-10-07～10-10 | Memory Write V1 逐阶段实现，专用 `diary_write` 保守收口 | 详细事实见 V1 归档；V2 不能回退到旧 `hold/grow` 合并路径 |
| 2026-10-12 | 综合 GitHub 代码、四份小家记忆文件与 OB/心潮只读审查，形成 V2 清单 | 仅建档；没有改代码、运行/导入生产记忆、审核私人历史正文 |
| 2026-10-12 | 完成 HIST-A 官方历史本地只读清点 | 聚合统计与两套本地程序交叉核验完成；原件不变，未让 LLM 阅读正文，未上传或写入 OB；HIST-B/C 暂停，保留分支、非普通内容类型、复合来源 ID 与附件隔离风险 |
| 2026-10-12 | 完成 MV2-00 安全基线只读审查 | 确认 OB 3.6.14、心潮 3.3.9、网关及 diary 合同；记录注入/写入统计。现有恢复材料有效但落后，最终 diary 与网关改动尚未形成完整可重建基线 |
| 2026-10-12 | 制定 MV2-01 部署前可靠恢复方案 | 仅更新方案，未创建生产备份、停服或恢复；MV2-01 未开工，HIST-B/C 继续暂停 |
| 2026-10-12 | 执行并验收可靠恢复基线 | 受限本地恢复集完成；生产停机 23.426 秒后恢复；OB 官方导出/停服卷一致，SQLite/归档/镜像/网关源码校验及隔离 `created`/`duplicate` 验收全部通过；未修改生产数据或策略 |
| 2026-10-13 | 完成 MV2-01 开发与隔离测试 | 新增证据门检索、schema 1 机器合同、小家严格适配及心潮白名单 overlay；282 项测试通过，安装/精确回退/重装通过；未部署生产，未接入普通聊天；HIST-B/C 继续暂停 |
| 2026-10-13 | 补齐 MV2-01 安装中断安全 | OB/心潮 overlay 改为预检、同盘暂存、原子替换及持久事务日志；安装/回退各阶段中断可识别恢复，重复操作幂等；总计 288 项回归通过。新增真实样本漏召回验收关注点；仍未部署生产 |
| 2026-10-13 | 首次受控生产部署尝试并完整回退 | 预检与 OB overlay 安装通过；心潮因只读 rootfs 在首次暂存时失败，未形成半安装。OB overlay 随即精确回退，三个服务恢复健康，未执行真实查询、MV2-02 或 HIST-B/C；MV2-01 仍待验收 |
| 2026-10-13 | 验证心潮只读单文件挂载与回退 | 同一 3.3.9 镜像保持只读 rootfs；overlay 启动、四工具转发、白名单过滤及移除挂载回到旧合同均通过，隔离资源已清理，生产未改变 |
| 2026-10-13 | MV2-01 单文件挂载生产重试并自动回退 | 预检、恢复集、117 项心潮回归及 Compose 校验通过；两次重建均因生产挂载验收未取证通过而失败关闭，OB/网关/Compose 精确回退，三个服务与队列健康。未调用 SiliconFlow；MV2-01 仍待验收，MV2-02、HIST-B/C 继续暂停 |
| 2026-10-13 | 定位生产挂载验收差异并修正验收器 | 排除当前 Compose 选择歧义；历史失败因缺少回退前快照无法唯一追溯。新增结构化 Windows 路径验收和失败前脱敏快照，隔离正反例通过；生产未改变，未调用 SiliconFlow |
| 2026-10-13 | 使用显式 Compose 与新验收器执行受控生产尝试 | 挂载只读属性与容器内 overlay 哈希实际正确，但 Docker Desktop 将 Windows Source 表示为 `/run/desktop/mnt/host/d/...`，触发 `source_path`/`host_declaration` 假阴性；快照先保存，随后精确回退，三个服务和队列健康，两条授权查询未发送，MV2-01 仍待验收 |
| **下一条待填写** | **等待确认是否修正 Docker Desktop 路径归一化** | 只补该表示映射与正反例测试；未获确认前不得再次部署、执行真实查询、MV2-02 或 HIST-B/C |

---

**维护规则**：这是一份长期更新的任务表，不是「一次性让 Codex 完成全部」的施工指令。新增需求先对照本文件判断是否属于当前目标；修改顺序需说明原因并获得 Sienna 同意。
