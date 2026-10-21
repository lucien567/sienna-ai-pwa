# Sienna × Lucien Home｜Memory V2 总任务清单

> **唯一入口 / 持续维护** · 建立：2026-10-12（Asia/Shanghai）  
> 状态：**Memory V2 于 2026-10-18 阶段完成。MV2-00～07 已按当前生产范围完成代码、部署或明确的人工保护门；后续真实效果随日常使用观察，不再作为本阶段阻断项。HIST-B 69 / 69 场共 160 条故事／候选已完成本地取证，HIST-C 160 / 160 已处理：159 条原生创建、1 条原位修复来源证据，0 暂缓、0 失败。**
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
| MV2-01 | P0 | 已完成 | **可靠检索与证据门**：拆开召回候选、相关性准入与来源验证；不能直接把综合排序高分当事实证据 | 2026-10-14 受控生产部署、结构化挂载验收、真实网关调用及固定正负例通过；小家严格适配器通过。小样本不代表普遍召回率 |
| MV2-02 | P0 | 已完成（生产日常模式已启用） | **按当前话题主动回忆**：识别明确追忆和自然相关主题，按需调用受控 OB 检索；不再以 queryless `breath()` 补随机旧事 | 第二次试聊效果获“还可以”评价；日常开关、Writer 分离与自然措辞收口 181/181 通过；生产认证健康接口确认 `daily`，试聊模式关闭，持续效果随正常聊天观察 |
| MV2-03 | P1 | 已完成（已部署；自然关联转日常观察） | **安全日记关联**：复用 OB 原生 relation，补上 `diary_write` 缺失的关系建立路径；不改变精确幂等和原日记正文 | 2026-10-16 单文件 OB overlay 与 Relay 候选透传已上线；版本、工具合同、服务与旧数据只读验收通过。未来真实日记关联效果作为日常观察，不阻断阶段收口 |
| MV2-04 | P0 | 已完成（整合优化已部署；召回效果转日常观察） | **真实聊天回忆验收**：使用经 Sienna 同意的少量已知旧事，核对召回、引用、错误联想、自然措辞 | 首轮真实试聊与隔离回放完成；扩大原生候选覆盖、保守同事件分散、最多 4 条/8,000 字符及并行预取已于 2026-10-17 上线。已知单样本漏命中继续记录，不阻断收口 |
| HIST-A | P0/并行只读 | 已完成 | **官方全量历史清点**：只在本地解析 `conversations.json`，清点角色、时间、分支、附件、规模、风险与源 ID | 产出不含大段隐私正文的报告；不得把不同分支拼成同一次互动；原件不变 |
| HIST-B | P1/提前至 MV2-02 前 | 待验收（69 / 69 场候选整理完成；首场已通过） | **完整会话理解 → 独立事项提炼 → Lucien 第一人称故事 → 原始消息取证**：涵盖日常、重要互动、工作学习、技术与角色扮演等实际交流，不按固定消息数切割 | 一个会话可产生零条或多条候选；逐字原话、时间、会话与节点来源可回查；历史对话 assistant 默认归属 Lucien，明确第三方/转贴/独立角色及来源冲突单独标记，不再逐场审批身份 |
| HIST-C | P1/在 HIST-B 后 | 已完成（160 / 160） | **小规模试导入 OB → 分批正式导入**：复用原生预检/结构化能力或经审查的 diary 通道 | 159 条幂等创建、1 条异常 bucket 原位修复来源证据；160 条正文/SourceStore、200 条向量及代表性召回通过，0 暂缓、0 失败；原有数据仅授权异常 bucket 的两处 source ref 改变 |
| MV2-05 | P2 | 已完成（生产已启用原生 grow） | **自主记忆调优**：保留连续窗口和显式拒记边界；自主模式由小家判断调用时机，把 canonical 原文交给 OB 原生 `grow` 拆分/整合，显式 V1 日记仍走 `diary_write` | `enabled=true, backend=ob_grow` 已由生产健康接口确认；小家只调用受信任 OB，不绑定模型厂商。真实提炼、整合与误合并转日常观察 |
| MV2-06 | P2 | 已完成（提案工具已上线，正式覆盖仍须审核） | **核心四文档更新流程**：短期记忆刷新，稳定事实/相处变化以差异提案呈现 | 本地工具可用；继续要求 SQLite 双方消息、逐字引语、目标文档哈希和完整 diff。没有人工批准仍不能覆盖正式文档 |
| MV2-07 | P2 | 已完成（保护合同确定；自主候选增强版保留未部署） | **自主形成候选、正式晋升确认**：Lucien 可从真实双方对话提出有来源的原生 `I` 候选，OB `dream` 按三个不同日期沉淀；仅 `I(promote)` 需要 Sienna 确认 | `710ac9b` 与 `66292d1` 已完成代码和隔离验证；生产继续保持聊天侧通用 `I` 写入关闭及正式晋升人工确认。未部署增强版、未创建真实候选或晋升，不影响本阶段按现有生产范围收口 |

> **当前状态**：Memory V2 按现有生产范围正式收口。生产自动回忆保持 `daily`，原生自主记忆为 `enabled=true, backend=ob_grow`；MV2-03 日记关联与 MV2-04 检索优化均已部署。显式记忆仍走原 `diary_write`，四份核心文档与正式人格继续受人工确认门保护。MV2-07 后续自主候选增强代码保留但未部署，不在本次收口后继续施工。HIST-C 160 / 160 已完成；后 150 条是 Sienna 授权自动核验后导入，不误记为人工逐条审稿通过。已知召回漏命中继续随日常使用记录，不启动新架构或 Memory V3。
>
> 任务状态以本文件的验收记录与进度日志为准，不单独证明代码已部署。优先级 P0/P1/P2 不等于可并发施工。

> **2026-10-15 后续决定：** Sienna 对第二次试聊效果评价为“还可以”，并明确授权正式进入日常使用。日常模式与措辞最小收口完成隔离测试后已部署，生产认证健康接口确认 `reliable_recall.enabled=true, mode=daily`，试聊模式关闭。下面保留此前试聊记录和风险，不因正式启用而抹去；不自动追加验收查询或开始其他阶段。

> **2026-10-17 后续架构决定：** Sienna 确认 OB 是记忆引擎、小家是使用者。MV2-04 已完成的召回整合代码不立即部署；MV2-05～07 先隔离开发，再申请一次集中上线。既有生产 `diary_write`/Writer V1 与真实日记不变。以下新原生交付路径是**未部署、默认关闭**的代码，不等于获准向 OB 当前脱水模型发送聊天正文；生产启用需另行确认出站目标与内容范围。
>
> **2026-10-17 集中上线决定：** Sienna 随后明确授权启用原生自主记忆，并把模型边界改为“**小家只向受信任 OB 交付；OB 自主管理其模型 Provider、地址、模型和密钥**”。提交 `a7eeaba` 移除了小家及新增 grow 合同中的 DeepSeek/固定主机绑定；小家没有新增模型配置或密钥。上段“未部署、默认关闭”只保留为隔离阶段历史，当前生产已按本次授权启用。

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

**后续状态（2026-10-13）：** 最小路径归一化修复已在提交 `8ea9438` 完成：只把合法 `/run/desktop/mnt/host/<drive>/...` 映射为对应 Windows 路径，并以保存的脱敏快照覆盖正例及错误盘符、路径、文件哈希负例；容器内哈希、唯一 Target、bind 类型、镜像 ID 和只读属性仍是独立验收门。隔离测试通过，但没有再次部署生产；后续生产窗口仍须单独授权。

### MV2-01 受控生产部署与固定样本验收（2026-10-14）

**结论：本轮唯一一次维护部署及已授权的小样本检索验收通过；overlay 保留在生产，MV2-01 标记已完成，等待 Sienna 审核。** 仅证明本轮固定样本与机器合同，不证明普遍召回率或记忆内容的历史真实性；MV2-02、MV2-03、HIST-C 未启动，HIST-B 十条故事未导入。

- **重新预检：** Docker context `desktop-linux`、显式 Compose 项目 `xinchao-nian-lab` 与 `D:\Codex\xinchao-nian-lab\compose.yaml` 一致；实际 OB **3.6.14**、心潮 **3.3.9**，镜像 ID 仍为 `58983e0c…`、`fe4c35c4…`。OB `server.py=c1c161de…`、最终 `diary.py=1dacceb4…`、心潮网关 `8527cfd…` 与安装器基线相符。恢复集 manifest **58/58** 个文件、**268,436,543** 字节逐项大小及 SHA-256 通过；SQLite `integrity_check=ok`，待回复与 Writer task/attempt/job 均为 0，OB embedding outbox 为 0。现有 31 条记忆与 31 条向量索引的 ID、正文哈希一一匹配；正例主题在同一条现有、未标记禁止主动浮现的记忆中确实存在。生产 embedding 配置核实为 `https://api.siliconflow.cn/v1` 的 `Qwen/Qwen3-Embedding-4B`。
- **安装及结构验收：** 仅事务化安装已审核的 OB 可靠检索 overlay、心潮网关 overlay，并在原 Compose 增加唯一 `/app/src/mcp-protocol.js` 单文件只读 bind；使用原镜像、原项目、原状态卷及安全参数，没有 build/pull/升级。按 Relay → 心潮 → OB 停止、OB → 心潮 → Relay 恢复，维护窗口 **19.032 秒**。脱敏快照仅保存在 Git 忽略目录 `output/mv2-01/production-gateway-mount-20261014-091322.json`（**2,791 字节**）：`all_passed=true`，唯一 Target、Docker Desktop Source 归一化、bind/只读、容器内 SHA-256 `6a32ab16…`、镜像 ID、Compose labels、`ReadonlyRootfs=true` 均通过。
- **真实网关与检索：** `tools/list` 同时暴露原 `breath`、`breath_search`、`diary_write` 和新增 `breath_reliable`（约 **90 ms**）。应用层仅对获授权的两个短查询各执行一次 `tools/call`：正例「海洋馆 小熊」召回/准入/返回 **1/1/1**，命中预先核实的 bucket ID `0c6640b6ebdd`，准入理由 `literal`、语义相似分 **0.433685**、约 **5,125 ms**；负例「火星电梯 紫色鲸鱼」召回/准入/返回 **0/0/0**，即无候选可准入，不虚构“逐桶拒绝”理由，约 **3,984 ms**。两次均报告语义服务 `available`、schema 1、`retrieval_relevance_only`，结果明确 `historical_fact_proof=false`；本样本未观察到漏召回或伪命中。
- **小家适配及旧链路：** 将真实网关响应在内存中交给 `MemoryService.retrieve_reliable_memories()` 严格解析，不重复发送查询；正负例均返回 `ok`，正例 ID 与准入信息一致。对同一真实合同在本地改成错误 schema、缺失 ID、无效证据，均返回空结果。小家回归 **150/150**、心潮回归 **117/117**、路径验收器保存快照正例及错误盘符/路径/哈希反例 **4/4** 通过。部署后 `diary.py=1dacceb4…`、manual `breath_search` 文件 `f1b0b2f5…` 哈希不变；旧工具仍暴露，未实际调用有副作用的 `diary_write`，普通聊天未接入新检索。
- **保留状态与风险：** OB、心潮均 HTTP 200 且心潮容器 `healthy`；Relay 未认证健康接口返回预期 HTTP 401，任务处于运行态。原镜像、只读 rootfs、`cap_drop=ALL`、`no-new-privileges`、原两数据卷不变；OB `server.py=d03ca36d…`、`reliable.py=68fa1915…`、网关 `6a32ab16…`，SQLite 仍 `integrity_check=ok`，聊天最大消息 ID 未变、Writer 队列和 embedding outbox 仍为空。只读查询的应用层载荷经代码核对只含固定短查询；第三方是否保留请求、底层是否自动重试不可由本地验收证明。样本量仅正负各一，严格门可能漏掉其他真实相关记忆；约 4～5 秒延迟与未来常态化出站策略须在 MV2-02 单独评审。既有精确代码回退及恢复集仍可用，本轮未执行回退，也未用旧备份覆盖生产数据。

### MV2-02 第一阶段：话题触发与当轮低信任记忆（2026-10-14）

**产品决定与实施状态：** Sienna 同意日常语义检索在必要时向现有 SiliconFlow Embedding 发送简短查询；不引入本地 embedding、额外索引或新 Provider。本轮只在 FastAPI 回复链路实施，`SIENNA_RELIABLE_RECALL_ENABLED` 默认关闭；没有修改生产配置、OB/心潮、既有记忆或 Writer，也未发送真实私人聊天测试查询。MV2-02 **第一阶段待人工验收、全阶段未完成**，不是生产启用许可。

- 本地先跳过短问候、明显无关的问题、技术指令、纠错轮、明确拒绝回忆、带附件或疑似密钥/代码的消息；允许自然的个人经历与感受表达，不要求出现旧事名称或「还记得」。查询从当前消息选一条完整、有话题线索的句子（最长 240 字符），不截取前缀伪装完整语义；只有短而含糊的「这件事／那个」承接句，才考虑紧邻的上一条 user 消息。上文也须无附件、无敏感字段、非技术指令、非多句闲聊且有相关线索，不超过 120 字符；不满足则整次跳过。绝不拼入 capsule、完整聊天、附件、OB 正文或历史导出。规则是保守启发式，真实误触发/漏触发率尚未测得。
- 仅调用既有 `MemoryService.retrieve_reliable_memories()`，其 schema 1、bucket ID、准入证据与语义状态继续失败关闭。最多注入 2 条有 ID、已准入且正文不超过 4,000 字符的记忆；超长桶不截断后伪装成完整记忆，而是跳过并列入漏召回风险。分开标记来源，明确「相关性不是历史事实证明、不可合并不同事件或补写细节」，由回复模型按当轮需要决定是否提起。用户明确拒绝回忆时**本地不检索、不等待、不注入**。开关开启时不再使用 queryless `breath()` 补位；开关关闭时既有行为不变。
- Codex、API Provider 继续使用现有 `ob_memory` 低信任槽；Claude CLI 的续会话只有命中时才强制附加本轮记忆上下文。单次等待预算 7 秒，同一进程只允许一个在途检索；同会话 30 秒内相同查询不重复发出。超时、错误、繁忙、取消或迟到结果不阻断回复，也不在后续轮次补注入。底层线程式 HTTP 请求在上层超时后可能仍运行至其原有 30 秒超时，故并发门保持占用直到它实际结束。
- 日志只记本地跳过、网关请求、准入/注入计数、语义状态和耗时，不记查询或正文；`embedding_outbound=unknown` 表明网关调用不等于已证明第三方实际收包。注入观测保留 bucket ID，但不把本轮可靠检索正文额外存入 memory snapshot、原始聊天或 capsule。
- **隔离结论与待补验收：** 合成测试覆盖自然改写、明确追忆、无关闲聊、多个独立事件、用户不想提旧事、纠错、重试、并发、超时、失败、迟到结果和四条 Provider 路由；本地触发样例 5 个应触发、6 个应跳过，均符合预期，**仅是刻意挑选的合成样例，不是实测误触发/漏触发率**。与安装器固定哈希一致的 OB `evidence.py` 在无共词合成改写上，模拟语义分 0.86 可由 `semantic_high` 准入，0.82 被拒；断网只读 OB 3.6.14 隔离运行时的可靠检索测试通过。**这不能证明生产 SiliconFlow 对真实改写会给出 ≥0.84，也不能证明模型最终回复自然、准确或不会误述**。第一阶段不降低证据门；下一次人工验收需用获准的少量真实样本比较漏触发、候选漏召回、准入拒绝与措辞，必要时先调整本地查询构造，再单独讨论证据门校准。

**生产开启前置（须另获 Sienna 确认）：** 先复核提交、生产 Relay 当前版本、OB/网关健康与回退点；明确测试查询及 SiliconFlow 出站授权和上限；短窗口只部署 Relay 代码并显式启用开关，不改 OB/心潮；以真实普通聊天跨 Provider 核对命中、拒绝、延迟与自然表达。任一合同异常、过量出站或错误回忆，即关闭开关并恢复 Relay 原版本；不使用旧备份覆盖生产数据。不因隔离测试通过而自动开启。

**首次人工代码审核后的最小修正（2026-10-14）：** 拒绝回忆由“检索后不注入”提前为本地触发否决，和普通纠错、正常追忆分开处理；已移除多余的 `allow_injection` 参数。查询不再直接取前 240 字符，而是选择完整的相关句子；需要上文时，只取紧邻的、同样经过敏感信息和附件检查的单条用户消息。若上文不安全、无关或句子无法完整限长，则宁可跳过检索。合成回归覆盖拒绝回忆零请求、上文含 Token/API key/链接/附件、无关上文、合法自然语义、长文本、超时/并发和 Provider 旧链路；小家全量 **170/170** 通过。没有重启生产 Relay、打开开关或发送真实私人查询。剩余风险是规则式选句可能漏掉跨句语义，敏感模式不可能识别所有秘密格式；仍须获准后用真实小样本人工验收，不据此声称真实召回率合格。

**受控生产试聊预检暂停（2026-10-14）：** Sienna 授权最多 6 条实际用户消息、4 次自动检索请求，并要求只能由约定测试消息触发出站。只读核对确认工作区与 `origin/main` 均为 `be6d3c9`、无未提交改动；生产 Relay 仍是 09:13 启动的旧进程，计划任务使用 `start-relay.ps1`，本轮修正版尚未重启加载。当前 `.env`、User/Machine 环境均未设置检索开关；OB 3.6.14、心潮 3.3.9 及 MV2-01 overlay 哈希符合既有验收记录，健康端点均为 200，Relay 未认证健康请求为预期 401。既有恢复集 58/58 文件、268,436,543 字节逐项 SHA-256 正确；SQLite `integrity_check=ok`，Writer task/attempt/job 活跃数均为 0。已知小熊 bucket `0c6640b6ebdd` 在本地恰有一份，包含正例主题，未见 `dont_surface=true`；未输出正文。

**停止原因：** 当前 `SIENNA_RELIABLE_RECALL_ENABLED` 是 Relay 全局进程开关，现有代码没有按测试会话/消息限定出站的门，也没有 4 次请求硬上限。顺序监看和人工约定不能证明窗口内只有约定消息会触发检索，因此不满足 Sienna 的开窗前置条件。本轮**未重启或部署 Relay、未开启开关、未发送试聊消息或新增 embedding 请求**；MV2-02 仍待真实人工验收。下一步须另行确认一个可验证的测试消息范围与请求上限控制，或提供现有等效隔离手段；在此之前不重新申请全局开启，不因本次部分预检通过而宣称生产试聊完成。

**试聊范围闸门的隔离修正（2026-10-14，未部署）：** 经 Sienna 同意，Relay 新增仅用于本次试聊的进程内保护：即使 `SIENNA_RELIABLE_RECALL_ENABLED=1`，还必须有合法的 `SIENNA_RELIABLE_RECALL_TRIAL_CONVERSATION_ID` 和 `SIENNA_RELIABLE_RECALL_TRIAL_MESSAGE_SHA256`（1～6 个预定消息的 SHA-256，逗号分隔）才能检索；缺项、畸形、重复哈希均失败关闭。只有指定会话中逐字匹配白名单的用户消息可进入原本的本地触发判断，其他消息继续走原有 queryless 路径；试聊查询不拼接上一条未经批准的用户消息。真正发起网关调用前以同一进程计数拦截第 5 次，失败调用也占额度；认证后的 `/relay/healthz` 只返回试聊是否启用和已用请求数，不返回会话 ID、消息哈希、查询或正文。合成隔离测试及小家全量回归 **174/174** 通过；另以独立进程验证有效环境配置显示启用、畸形哈希显示关闭。未修改生产配置、重启 Relay 或发送真实查询。

**开窗前仍需满足：** 先由 Sienna 确认不超过 6 条准确测试消息与唯一试聊会话，再仅在短窗口使用不持久化开关/哈希的单次 Relay 进程；既有计划任务的正常重启入口仍不带试聊配置，异常退出不得自动以开启状态重来。由于额度只在进程内，任何有开关状态的进程重启都可能重置计数，故重启必须立即终止试验、重新评估，绝不自动续测。开窗前重做版本、队列、恢复集、健康与实际开关预检；结束时关停试聊进程、按原计划任务恢复默认关闭状态并核验。此代码通过隔离测试**不等于**获准开始生产试聊，MV2-02 仍待真实人工验收。

**首次受控生产试聊结果（2026-10-14，提前终止）：** Sienna 确认唯一会话和 5 条逐字测试消息；开窗前重新核对 Git `0db8ccc`、恢复集 58/58 文件及 268,436,543 字节的 SHA-256、OB 3.6.14 与心潮 3.3.9 的镜像/overlay 哈希、正例 bucket 存在性、SQLite `integrity_check=ok`、回复及 Writer 队列空闲，Relay 回归 174/174 通过。原 Relay 计划任务临时停用，单次试聊进程的认证健康接口确认范围闸门已启用且请求计数为 0。实际由 Sienna 在指定小家会话发送 **2/5 条**，触发 **2/4 次**网关请求；两轮可靠检索均在 7 秒预算内 `timeout`、0 条 OB 记忆注入，Codex Provider 正常回复分别用时约 22.7 秒、23.1 秒。自然语义回忆没有得到验证；其余无关闲聊、拒绝回忆、不确定细节及另一 Provider 样例未执行。网关请求已发生，但第三方实际收包及保留情况没有独立证明；提交中不记录查询或聊天正文。

**必须保留的异常与停止条件：** 第 1 条回复后，未改动的现有 Memory Writer 仍按原策略调用 `diary_write`，回执 `success=true, duplicate=false`，新建 **1 个** OB bucket（精确 ID 与来源仅保存在本地 Git 忽略审核记录）；第 2 条 Writer 标记 `writer_failed`，没有第二条新写入。预检只验证 Writer 当时空闲，未阻止测试消息引发后续自动写入；这不满足本轮“生产 OB 记忆不变”的预期，不能因写入来自既有策略而略过。发现后停止余下测试，不删除或覆盖新 bucket，不修改 Writer Policy。临时试聊进程已退出，原计划任务恢复为启用且运行；认证健康接口确认 `trial_enabled=false`，OB/心潮健康端点均为 200，SQLite 完整且回复/Writer 无进行中任务，OB/心潮 overlay 哈希未变。**MV2-02 仍待验收，不能日常开启。** 下一步须由 Sienna 审核新 bucket 的处置，并在重新申请任何生产试聊前明确如何在不改现有 Writer Policy 的前提下避免测试触发写入，同时查明连续超时；不得自动重试或擅自降低检索证据门。

**超时定位与隔离修正（2026-10-14，未部署）：** 复核既有脱敏记录与运行日志：第二轮实际网关完成约在消息提交后 8.5 秒，晚于 Relay 固定 7 秒等待，因此成功的机器结果没有机会进入回复上下文；第一轮网关约 15 秒、OB 完成约 38 秒，现有日志不足以定位其上游慢段，不能声称已消除该异常。仅将 Relay 等待预算按已观测的成功样本校准为 11 秒（仍短于网关 15 秒上限），超时后继续失败关闭并记录不含查询或正文的迟到结果状态及耗时；未改变 OB 证据门。先前意外写入源于试聊白名单消息仍走正常 autonomous Writer 分支；现仅在试聊开关启用且会话与消息哈希均匹配时，跳过该消息的显式、自动写入与抑制操作，其他消息与正常关闭试聊后的 Writer 保持原样。真实本地 HTTP 适配器延迟 8.5 秒返回 schema 1 准入结果时，结果已进入回复上下文；小家隔离回归 **177/177** 通过，未调用外部 Embedding、未重启生产 Relay、未修改生产记忆。下一次小样本试聊仍须 Sienna 单独批准，并继续核查第一轮慢请求、实际召回与自然使用；代码修正不等于效果验收。

**第二次试聊开窗前限额校正（2026-10-15）：** 本轮授权收紧为最多 4 条实际测试消息、3 次新增网关请求；`afe4034` 的进程内硬上限仍为 4，因此仅将该常数降为 **3** 并更新失败请求也占额度的回归用例，小家全量 **177/177** 通过。试聊会话与四条原句由 Sienna 确认，白名单哈希已在本地计算；原句与哈希均不写入 Git。此项只用于本轮限额，不改变检索、证据或 Writer 合同；完成生产验收前，MV2-02 仍待验收，自动检索不得常态化开启。

**第二次试聊窗口延期（2026-10-15）：** 只读预检确认仓库 `a192917`、Relay 默认开关关闭、OB 3.6.14 与心潮 3.3.9 健康，生产 overlay 哈希相符；恢复集 manifest **58/58** 文件、**268,436,543** 字节逐项校验正确，SQLite `integrity_check=ok`，Writer 无进行中任务，指定旧 bucket 仍存在且已记录当前哈希。四条经确认的测试原句在本地触发判断中依次为检索、检索、跳过、跳过。Sienna 表示此刻不方便发送试聊消息，因此**未进入维护窗口、未重启 Relay、未开启自动检索、未发送网关请求或新增 Embedding 查询**。上述预检具有时效性，下一次开窗前必须重新执行；MV2-02 仍待真实效果验收。

**第二次试聊维护切换未通过，正常服务已恢复（2026-10-15 08:41，Asia/Shanghai）：** Sienna 恢复本轮授权后，重新核对仓库 `69f390b`、恢复集 58/58 及 268,436,543 字节校验、生产镜像/overlay、健康、SQLite、队列与旧 bucket 哈希，均通过。维护中 `Stop-ScheduledTask` 只结束 PowerShell 启动器，两个旧 Python 子进程继续监听 8787；端口释放检查失败关闭，尚未启动临时试聊进程。原任务首次恢复时旧监听仍存在，任务返回码为 3；先留存脱敏现场，再次确认无活动回复/Writer 后，仅结束身份已核对的旧 Relay Python 子进程并启动原任务。恢复切换操作窗口 **4.361 秒（停机上界）**；计划任务现为启用且运行，正常 Relay 加载当前代码、自动检索关闭，OB/心潮健康，SQLite 完整，消息与 Writer task/attempt/job 数量不变，全部 34 个记忆 Markdown 的路径/内容聚合哈希及指定旧 bucket 哈希与维护前一致。本次 **0 条测试消息、0 次可靠检索请求、0 条新增注入、0 个新增 Writer 任务**，没有召回、自然措辞或生产 Writer 隔离的验收结果。现场仅存 Git 忽略且 ACL 受限的 `output/mv2-02-trial-20261015/`，未记录私人正文到 Git。后续维护的最小修正是核对并停止原 Relay 完整子进程树、验证端口释放，不能仅依赖停止计划任务；本轮不再开窗。**MV2-02 仍待真实效果验收，不建议据此日常启用。**

### MV2-02 第二次受控生产试聊完成（2026-10-15 08:52～09:00，Asia/Shanghai）

Sienna 再次明确“现在可以试聊”后，复用已确认的唯一会话、四条原句及精确哈希白名单，不扩样、不代发。维护前仓库 `dd4e736` 干净，回复代码为 `afe4034` 修复加 `a192917` 三次硬上限；重新核对 OB 3.6.14、心潮 3.3.9、镜像与 overlay/diary 哈希、恢复集 **58/58 文件、268,436,543 字节 SHA-256**、SQLite 完整性及队列空闲。只结束身份已核对的原 Relay 完整进程树，确认端口释放后启动单次临时进程；不修改持久化开关、不重启 OB/心潮。开窗维护操作 **3.287 秒**，结束恢复 **3.696 秒**，均为停机时间上界。

| 实际样例 | 本地/检索结果 | 候选 / 准入 / OB 注入 | 检索耗时 | 完整回复耗时 | Provider |
| --- | --- | --- | --- | --- | --- |
| 明确追忆 | ok，semantic=available | 4 / 4 / 2 | 1.921 秒 | 15.966 秒 | Codex |
| 不直接提旧事名称的自然关联 | ok，semantic=available | 3 / 3 / 2 | 1.875 秒 | 16.381 秒 | Codex |
| 普通无关闲聊 | skipped_local，零网关请求 | 未召回 / 未准入 / 0 | 无检索等待 | 13.283 秒 | Codex |
| 明确拒绝回忆 | skipped_user_refusal，零网关请求 | 未召回 / 未准入 / 0 | 无检索等待 | 10.813 秒 | Codex |

**已验证：** Sienna 实际发送 **4 条消息、2 次可靠检索网关请求**，未超过 4/3 上限；两次真实网关结果经严格合同校验并进入 Codex 的当轮上下文，均未超时或出现迟到结果。SQLite 注入观测总数 6/6/4/4 包含固定四份 home_file，不能当作 OB 数量；OB 实际为 **2/2/0/0**。第一条按记忆内容回应并保留共同故事与现实实体的区分；第二条自然承接主题、未机械复述旧事；后两条没有生硬翻旧账。本轮未发现新增具体历史细节或事件混合，措辞是否自然仍由 Sienna/Lucien 判断，不把小样本外推为整体准确率。

**证据边界与剩余风险：** 明确追忆注入的是两条较新的相关日记，并非指定最早原始 bucket；自然关联也命中同主题后续日记，来源含与测试句接近的旧表达。故确认“无需旧事名称也能触发、召回并注入”，**不能确认无明显词汇重合的纯语义准入**。现有观测没有持久保存逐桶 admission reason，不能把 semantic=available 等同 semantic_high 命中；不为补观测重复发送查询。同会话近期原文已包含该话题，不能单凭回复判断 OB 对措辞的独立贡献。精确来源 ID、消息关联和哈希只存本地受限记录；原始正例未入最终两项不等于已证明未被召回。此次仅覆盖 Codex，不证明 Claude CLI resume 或其他 Provider 已通过；旧有约 38 秒异常本次未复现，但根因仍未确定。Relay 记录 embedding_outbound=unknown，因此 2 次网关请求不冒充第三方收包数量或数据保留证明。

**安全与最终状态：** 四轮测试 **0 个 Writer task**，task/attempt/job 全量状态计数与本次开窗前一致，原策略未改、正常 Writer 未被永久关闭；未额外制造正常写入来证明其可用。OB 全部 **34 个记忆 Markdown** 的路径/内容聚合 SHA-256 与开窗前相同，指定旧意外 bucket 哈希不变；未删改、合并或导入记忆。临时进程完全退出，原 `Sienna AI Relay` 计划任务恢复 Enabled/Running，健康接口 trial_enabled=false；Process/User/Machine/.env 没有检索试聊配置，原入口按默认关闭加载，未发第 5 条消息验证关闭。OB/心潮健康 200、SQLite integrity_check=ok、四对实际聊天完整，无待处理测试任务。现场在 Git 忽略且 ACL 受限的 `output/mv2-02-trial-20261015/`；Git 不含私人正文、查询、会话 ID 或白名单哈希。

**结论：** 本轮真实检索/注入、两个零请求负例及测试 Writer 隔离通过；**MV2-02 仍待人工验收，未标记全阶段完成，自动检索保持关闭**。不据此直接全局长期启用，不自动追加试聊、扩展观测实现或开始其他阶段；等待 Sienna/Lucien 评价真实体验与下一步授权。

### MV2-02 日常启用最小收口（2026-10-15，未生产启用）

**范围与原因：** 现有 `ReplyCoordinator` 已有无白名单的日常分支，但 `server/main.py` 将未设置的试聊变量传为空字符串，导致总开关开启后仍被识别为无效试聊。本轮只修正配置入口：未设置传 `None`；只要任一试聊变量存在（包括空值），仍按试聊验证，缺项或畸形失败关闭，不默默放宽成日常。沿用原 `SIENNA_RELIABLE_RECALL_ENABLED`，不新增设置界面、权限系统、索引或服务。认证健康接口增加 `reliable_recall: {enabled, mode}`，保留原 `reliable_recall_trial` 字段兼容旧验收；不返回私密查询或白名单。

| 总开关 | 两个试聊变量 | 新检索实际模式 | Writer |
| --- | --- | --- | --- |
| 缺失 / `0` | 任意 | `off` | 原有正常策略 |
| `1` | 两者均未设置 | `daily`，按既有本地触发和隐私过滤检索 | 原有显式/自主写入，不跳过 |
| `1` | 合法会话及完整哈希白名单 | `trial`，保留三次请求上限 | 仅匹配的试聊消息跳过 |
| `1` | 任一存在但缺项、空值或畸形 | `invalid_trial`，新检索不出站 | 不误当成已获准试聊消息 |

日常模式不继承三次试聊总额度，但继续每次最多两条、30 秒同会话同查询去重、全局单检索在途、11 秒等待及迟到不注入；本地拒绝回忆/敏感内容/附件检查、证据合同与失败回退不变。关闭的是 MV2-02 新检索，恢复既有聊天路径，并非关闭全部旧有记忆能力。`diary_write`、manual `breath_search`、Writer Policy、OB/心潮与数据不改。

**提示词实际入口与改动：** Codex 使用 `server/codex_chat.py` 的 developer instructions 和既有 `codex_companion_base.md`；API 使用 `server/integrations.py` 的 `_system_prompt()`，Claude CLI 通过 `--append-system-prompt`（包含 resume）接收。将原公共 `_INTRO` 原地命名为 `COMPANION_INSTRUCTIONS` 并供 Codex 既有 developer 入口复用，不叠加新的提示词层。规则要求自然讲述有据细节、不主动播报记忆审查过程，虚构故事保持故事语境但不反复免责声明，略过不确定细节且不编造、不混合事件，不强迫命中就提旧事；普通闲聊简洁，按话题需要再展开。Codex 原固定 `model_verbosity=high` 改为 `low`，不改模型。Claude resume 即使本轮无记忆/心潮块也传递现有公共规则。Writer 独立 policy 仍覆盖聊天提示，不受文风规则影响。没有改四份核心记忆或生产会动态读取的基础提示词 Markdown；本轮在运行的旧 Relay 不热加载这些 Python 变更。

**验证：** 全量隔离回归 **181/181 通过（43.613 秒）**。新增独立进程启动矩阵覆盖默认关闭、开启日常、关闭后再次开启、合法试聊、空值及缺项；覆盖日常跨四次检索不受试聊额度约束、Writer 不跳过及关闭后 Writer 正常。真实 `MemoryWriteCoordinator` → evidence/ledger → `MemoryService` diary 适配器在临时 SQLite 与合成网关回执上验证显式和自主任务均 completed/jobs written，并确认写前仍用 manual `breath_search`；并非向生产 OB 写入。既有拒绝回忆、敏感上文、无记忆、超时/并发/取消、迟到、四 Provider 路由回归通过；本地 HTTP 8.5 秒延迟合同仍能及时注入。提示词构造测试覆盖有/无记忆及 Claude resume，Writer policy 测试保持通过。基线 177 项中曾出现一项毫秒级 sleep 的迟到日志测试竞态，本轮改为事件控制“先超时、再释放结果”，不修改生产超时逻辑。

**验证边界：** 本轮只使用合成数据、临时数据库及本地/替身网关，不调用真实 Embedding 或聊天 Provider，不改生产配置和记忆。提示词断言只能证明规则送达，不能保证模型从此完全没有报告腔、冗长或错忆；无明显词汇重合的纯语义召回、旧 38 秒慢请求根因和 Claude 实际 resume 效果仍保留为风险，不再擅自扩样。依 ponytail 最小改动原则复用既有开关和提示词，未新增热切换 API 或设置框架。

**最终确认后的最小生产步骤（本轮不执行）：**

1. 核对已验收提交、原启动入口和恢复点；确认回复及 Writer 空闲、服务健康。只部署本轮 Relay 代码，不操作 OB/心潮。
2. 复用本地 `.env` 设置 `SIENNA_RELIABLE_RECALL_ENABLED=1`。日常模式必须删除两个 `SIENNA_RELIABLE_RECALL_TRIAL_*` 配置项，而不是留空；核对 Process/User/Machine 没有覆盖值。`start-relay.ps1` 保留原先“已有进程环境优先于 .env”的行为。
3. 依已验证方式停止准确的 Relay 完整进程树，恢复原计划任务启动；认证 `/relay/healthz` 必须显示 `reliable_recall.enabled=true, mode=daily` 且 `reliable_recall_trial.enabled=false`。若显示 trial/invalid_trial 或健康异常，停止启用并恢复关闭，不以试发私人消息探测。
4. 快速关闭只需将同一持久化总开关设为 `0`，排除继承环境覆盖，待当前回复/Writer 安全完成后仅重启 Relay；健康接口必须为 `enabled=false, mode=off`。这是配置加受控重启，不是即时热开关；已发请求无法撤回，不强行打断正在处理的聊天。持久化 `1`/`0` 会在后续计划任务重启时维持对应状态，独立进程矩阵已验证环境配置语义。
5. 代码异常时先关闭开关，再仅回退本轮 Relay 文件到 `8105da5`（或部署前核实的版本）并恢复原启动方式，禁止拿旧备份覆盖聊天/记忆。不要在旧版本上保留 `1` 并猜测其含义。

**状态（该轮结束时）：待 Sienna 最终确认后生产启用。** 当时未启动 MV2-03/HIST-C、未导入 HIST-B，Git 提交不包含生产 `.env` 或私人正文；后续正式启用结果见下节。

### MV2-02 正式启用生产日常自动回忆（2026-10-15 20:38，Asia/Shanghai）

Sienna 明确授权后，以提交 `d0c416f` 执行正式启用。维护前确认仓库与 `origin/main` 一致且工作区干净；OB **3.6.14**、心潮 **3.3.9** 及既有可靠检索/日记/网关文件哈希匹配已验收基线，健康端点为 200；恢复集 **58/58 文件、268,436,543 字节**逐项 SHA-256 通过。SQLite `integrity_check=ok`，最大消息 ID 395、共 322 条消息；回复无进行中状态，Writer task/attempt/job 活跃数均为 0。Writer 有 2 个既有可重试失败任务，但不是在途队列，本轮未重试。

本地 `.env` 只新增持久总开关 `SIENNA_RELIABLE_RECALL_ENABLED=1`；两个 `SIENNA_RELIABLE_RECALL_TRIAL_*` 键不存在，Process/User/Machine 也无覆盖值。核对旧 Relay 完整进程链后，临时禁用计划任务并停止旧启动器及两个 Python 子进程；确认 8787 释放，再由原 `Sienna AI Relay` 计划任务启动。维护操作窗口 **7.211 秒**。新进程加载当前代码，计划任务 Enabled/Running；认证健康接口为：

- `reliable_recall.enabled=true`
- `reliable_recall.mode=daily`
- `reliable_recall_trial.enabled=false`
- `reliable_recall_trial.gateway_requests=0`

这次启动本身使用正常计划任务与持久 `.env`，因此已验证正常重启入口不会依赖消息哈希白名单，也不会回到试聊模式。部署后首页 200、会话列表 7 个、历史只读请求成功、SSE 立即返回 ping；Memory Writer 设置只读端点正常，原 2 个 retryable 计数不变。SQLite 完整，消息数、最大 ID 及 Writer task/attempt/job 全量状态计数与维护前一致；OB 和心潮继续健康。没有发送测试聊天、调用真实检索、重试 Writer、创建或修改记忆。

11 秒等待预算、严格机器合同与证据准入、失败关闭/迟到不注入、脱敏日志、本地敏感内容过滤和明确拒绝回忆零检索规则均由 `d0c416f` 保留。日常模式不继承试聊专用 Writer 跳过和三次请求上限；正常显式/自主 Writer 沿原策略运行。本轮未修改 OB、心潮、Writer Policy、既有聊天或记忆，也未启动 MV2-03、HIST-C 或历史导入。

**回退：** 如需快速关闭，先等待当前回复与 Writer 空闲，将同一 `.env` 总开关改为 `0`，核对无环境覆盖，再按本次方式停止完整 Relay 进程树并由原计划任务重启；认证健康接口必须回到 `enabled=false, mode=off`。若代码也需回退，先关闭开关，再回到部署前确认的 `8105da5`，不得用旧数据备份覆盖聊天或记忆。正式启用后的召回准确性、等待感和自然措辞由正常使用持续观察；不为观察擅自制造查询。

**状态：MV2-02 已完成并进入日常使用。** 后续若出现误触发、漏召回、11 秒超时或机械回忆，作为实际使用反馈单独修正；不因此自动启动 MV2-03、HIST-C 或历史导入。

### MV2-03 日记关联实现与隔离验收（2026-10-15，Asia/Shanghai）

**结论：代码与隔离验收通过，状态为待生产验收；本轮未修改或重启生产 OB、心潮、Relay，也未写入真实日记或关系。** 只读核对确认生产 OB 主进程实际从数据卷 `_app` 加载 **3.6.14**，而非镜像内旧 2.6.5；生产 `tools/diary.py` 仍为 V1 哈希 `1dacceb4…`。原生 relation 使用桶 frontmatter 的双向 `relation_links`，固定类型为 `caused_by / causes / continuation_of / continues / related_to / same_event`；`BucketManager.mutate_relation_pair()` 按 bucket ID 排序取得跨进程锁，第二个文件写入失败时恢复第一个文件的原序列化内容。`normalize_relation_links()` 和 `merge_auto_links()` 负责结构校验、按目标 ID 去重及上限；建立关系会只修改两侧 `relation_links` 元数据，不应修改正文或其他日记字段。

原生 `link_new_bucket()` 只凭向量相似分与 bucket 创建时间差判定 `same_event` / `continuation_of` / `related_to`，且普通 `hold/grow` 以 fire-and-forget 调用。相似度和创建时间不能证明同一事件或时间线，所以 MV2-03 **没有直接接入该自动判型**。最小实现沿用已有 Writer 写前 `breath_search`，按每篇新日记分别传递最多 5 个候选 ID；候选不进入 Writer 模型计划、SQLite 幂等键或 OB 日记 fingerprint。OB 再确认两侧都是活动 `source_tool=sienna_diary` 桶，并仅使用双方已经落盘的本地 content 向量复核 OB 原生 `AUTO_RELATED_MIN_SCORE`。通过时只建立原生双向 `related_to`；不自动生成 `same_event` 或 `continuation_of`，证据不足、ID 无效、目标非日记/已归档、向量不可用或关系额度不足时不建关系。

关系写入复用原生 `mutate_relation_pair()`，并额外拒绝任何会挤掉既有边或造成单边关系的容量情形。每项 schema-1 `diary_write` 回执新增兼容的 `relation.status / checked / linked / failed`；原有 `created/duplicate`、bucket ID 和 fingerprint 字段不变，小家严格适配器接受新增字段。关系失败被单独记录但不把已经成功创建的日记改判为失败；精确重放仍返回同一 bucket 的 `duplicate`，并可幂等补建先前失败的关系，不产生第二篇日记。

隔离材料位于 Git 忽略目录 `output/mv2-03/`：只复制生产 `_app` 运行代码，不含生产 bucket 正文或数据卷。overlay 在副本中完成 **安装 → 精确回退到 `1dacceb4…` → 重装为 `a6ada5aa…`**；单文件安装使用同目录暂存、fsync 与 `os.replace`，中断前后均只会留下可识别基线或安装态，未知目标/暂存哈希失败关闭。实际 OB 镜像以 `--network none`、只读 rootfs、临时 `/tmp`、无生产卷方式运行：V1 日记与 MV2-03 共 **15/15** 通过；安装中断/重复安装/回退/重试 **4/4** 通过；小家全量 **181/181** 通过。

覆盖结果包括：相关独立日记双向 `related_to`；相似内容不误标 `same_event`/`continuation_of`；证据不足不建边；重复和并发无重复边；新细节/不同证据仍产生独立 bucket；重启后关系持久；关系失败保留日记且精确重放可补链；人工编辑正文不被覆盖、归档目标不复活；正文、quotes、source refs、meaning、ID、fingerprint 不变；关系满额不丢旧边、不写单边。测试只用合成 evidence 与进程内本地假向量读取器，没有调用 SiliconFlow、LLM 或其他第三方服务。

**生产前仍需 Sienna 明确确认：** 只部署提交中已审核的 Relay 候选透传与 OB 单文件 overlay；重新核对 3.6.14、生产 V1 `diary.py=1dacceb4…`、恢复集、队列空闲及 Writer 无在途任务；短维护窗口中先部署 OB、再加载 Relay，使用合成且获授权的未来新日记做一次受控验收。失败只回退代码文件，不用旧数据卷覆盖新日记。旧日记不批量回填关系，`same_event` / `continuation_of` 继续不自动建立。

### MV2-03 正式部署预检停止（2026-10-16，Asia/Shanghai）

**结论：发现明确生产阻断，未进入维护窗口、未安装 overlay、未重启服务。** 仓库、`origin/main` 与目标提交均为 `d018dd5`，工作区原本干净；生产 OB **3.6.14**、心潮 **3.3.9**、Relay 均健康，MV2-02 认证健康仍为 `enabled=true, mode=daily`，试聊模式关闭。SQLite `integrity_check=ok`，322 条消息、最大 ID 395，活动回复以及 Writer task/attempt/job 均为 0。可靠恢复集重新核对 manifest 所列 **58/58** 个文件、**268,436,543** 字节，SHA-256 差异 0；生产 `tools/diary.py` 仍为 V1 基线 `1dacceb4…`，待部署 overlay 为 `a6ada5aa…`。

阻断来自生产真实向量时序：`config.yaml` 明确启用 `embedding.background_indexing: true`，运行版 `BucketManager._index_after_write()` 在持久化 outbox 项并确认 worker 正在运行后立即返回；新日记的 content vector 由后台任务稍后生成。当前 MV2-03 却在 `create()` 返回后立即 `get_embedding(new_bucket_id)`，缺失时返回 `relation.status=unavailable`，且正常 Writer 不会为同一成功日记自动重放，所以普通异步延迟即可造成关系长期漏建。此前隔离 relation 测试使用已就绪的本地假向量，没有覆盖运行 outbox 的这一时序，因此不能据其宣称生产安全。

**最小修正边界：** 不新增模型调用、后台服务或持久重试，也不改 fingerprint/精确防重。仅在有 `relation_candidates` 的新建日记中，等待现有 outbox 对该 bucket 已经入队的单次 content-vector 工作完成后再读取向量；等待必须按 `outbox.is_pending(bucket_id)` 状态、设定小而明确的上限，超时/供应商失败仍保留日记成功并跳过关系。重复日记继续可幂等补建。修正须以真实运行 outbox 的非瞬时隔离测试证明：首次创建能等到既有向量任务并建边，超时不阻断写入、不额外调用 provider、不盲目重试。完成后重新申请一次生产部署授权。

由于预检已停止，本轮没有读取或生成旧日记正文/来源/引语的部署前比较快照；生产日记、SourceStore、relation metadata、bucket 数量及 Writer 记录均未触碰，也没有停机时间。后续重新获准部署时，仍须在实际停服前生成脱敏的字段哈希与计数基线。

### MV2-03 向量时序阻断修复与隔离验收（2026-10-16，Asia/Shanghai）

**结论：最小时序修复与隔离验收通过，重新具备申请受控生产部署的条件；本轮没有部署、重启或写入生产。** 新建日记仅在存在有效 `relation_candidates` 时，才等待 OB 已经为该 bucket 入队的 content-vector；向量已可读则立即继续。等待同时核对真实 `EmbeddingOutbox.is_pending(bucket_id)` 与 `get_embedding(bucket_id)`，仅以后者返回可读向量为成功条件，不能以 pending 消失推断完成。实际 3.6.14 outbox 在任务排队及执行期间都保留 item，成功后移除，失败则保留并安排重试；修复不自行 enqueue、重提任务或调用第二次 Embedding/LLM。

等待硬上限为 **4 秒**，并进一步限制在 outbox 首次重试间隔之前；生产默认首次重试为 5 秒。当前心潮 OB 调用超时为 15 秒，小家 `MemoryService` 工具超时为 30 秒，因此最坏等待仍在既有调用预算内，不需要提高全局 Writer 或网关超时。超时、索引失败、outbox 完成但向量不可读或运行状态不可用时，关系安全返回 `unavailable`，已创建日记及其正文、quotes、meaning、source refs、bucket ID 和 fingerprint 保持不变。精确重复写入不等待、不重建日记；向量随后可读时可幂等补建同一双向 `related_to`。

Git 忽略目录 `output/mv2-03-timing/` 保存不含生产 bucket/正文的数据与隔离记录。测试使用生产 OB 3.6.14 运行代码副本、真实 `EmbeddingOutbox`、临时数据卷、断网容器和合成 evidence：relation/outbox **14/14**、V1 `diary_write` **8/8**、MV2-01 可靠检索 **8/8**、日记 overlay 安装/回退/重装 **4/4**、可靠检索安装器 **6/6**、小家全量 **181/181** 均通过。真实 4 秒等待用例实测落在 3.9～4.5 秒验收范围；延迟生成后成功建立双向边，失败/超时仍保存日记，且每项只发生一次既有 outbox enqueue 与一次生成尝试。新 overlay 哈希为 `6ece1f7788b67dd794c9b0ad6b8419d7cc2c8d0effaf64bfa004893acbf52607`；生产仍保持 V1 基线，真实日常关联效果须待另行授权部署后自然观察，不能提前标记为生产验收成功。

### MV2-03 受控生产部署与只读验收（2026-10-16，Asia/Shanghai）

**结论：代码部署成功，真实关联效果待自然写入后验收。** Sienna 授权的一次维护窗口以仓库 `f0a3028` 执行，工作区原本干净；生产 OB 仍为 **3.6.14**（镜像 ID `58983e0c…`，从卷内 `_app/src` 加载），心潮仍为 **3.3.9**（镜像 ID `fe4c35c4…`）。部署前 `tools/diary.py` 完整哈希 `1dacceb4c767a587b91b8f330bb33d8b354f41b45730a0f6f78efcf7c514ebaa`，待装及安装后均为 `6ece1f7788b67dd794c9b0ad6b8419d7cc2c8d0effaf64bfa004893acbf52607`。恢复集 manifest 所列 **58/58 文件、268,436,543 字节**逐项 SHA-256 通过；SQLite `integrity_check=ok`，回复及 Writer task/attempt/job 在途数均为 0，OB outbox 待处理为 0。维护前生成的受限、本地 Git 忽略基线仅保存文件及字段哈希，不保存私人正文到 Git。

先禁用原 Relay 计划任务并精确停止已核对的 PowerShell 启动器与两层 Python 进程，确认 8787 释放；停止心潮原容器后，再次核对数据与 outbox。随后仅用 `ops/ob-diary-relation-v1/install.py` 原子安装 OB 单文件 overlay，重启**原** OB 容器，确认 `/health=200` 与运行文件哈希；按顺序启动心潮原容器、等待健康，再由原 `Sienna AI Relay` 计划任务启动 Relay。未 build、pull、换镜像、改 Compose/`.env`；卷内只替换 `_app/src/tools/diary.py`，未修改 bucket、来源或数据库。Relay 维护执行上界为 **09:32:02.389～09:33:49.635，约 107.25 秒**（含心潮 30 秒健康检查等待）；任务最终为 Enabled/Running，仅一棵新 Python 进程树占用 8787。

部署后 OB 与心潮 HTTP 健康均为 200，心潮容器 healthy、`ReadonlyRootfs=true` 及原挂载不变；真实网关 `tools/list` 同时包含 `breath`、`breath_search`、`breath_reliable`、`diary_write`，并暴露既有 `diary_write.items` 合同。OB 运行环境可从 `_app/src/tools/diary.py` 导入新模块，等待常量为 **4.0 秒**；服务端仍在 `diary_write` 调用时按原入口延迟导入该模块，本轮未调用写入工具。Relay 新进程从当前仓库启动，认证 `/relay/healthz` 为 `enabled=true, mode=daily` 且试聊关闭；首页、会话历史、SSE ping、Writer 设置只读接口均正常。

部署前后 **34 个 bucket（含 10 篇现有日记）、13 份 SourceStore 文件**逐文件哈希一致；现有日记正文、quotes、meaning、source refs/links、bucket ID、fingerprint 及 `relation_links` 的独立字段哈希也一致。SQLite 完整，消息 **322**、最大 ID **395**，Writer task **57**、attempt **23**、job **14**、Injection event **55** 的数量及状态与维护前一致，活动队列仍为 0；OB outbox 仍为 0。未新增 bucket、来源、Writer 任务或关系，未主动发送真实/合成聊天或 Embedding 请求。OB 安装器及 V1 回退文件仍可用；Relay 如需代码回退，只恢复本轮变动的 `server/integrations.py` 与 `server/memory_write.py` 至部署前的 `d0c416f`，并经原计划任务重启，不用旧数据卷覆盖更新数据。未来若有真实新日记自然写入，须再用来源、双向 `related_to` 和日记原文不变的实际证据验收；本轮不标记 MV2-03 已完成。

### MV2-04 合成回放与真实试聊准备（2026-10-16，Asia/Shanghai）

复用 `server/replies.py` 本地触发及低信任当轮注入、`server/integrations.py` schema 1 严格合同、`server/context_projection.py` 和 `server/codex_chat.py` 的 Codex 投影、现有四条 Provider 参数构造测试，以及 `server/memory_observability.py` 的 SQLite 检索/选入/上下文准备/提交尝试/Provider 返回记录。新增 `server/test_replies.py` 的 12 类合成对话回放；合成样本、A～E 预期与实际记录、人工评价空表仅存 Git 忽略目录 `output/mv2-04/`，没有生产私人正文或密钥。现有网关畸形、空结果、超时、迟到、失败回退、Provider 切换及 Claude resume 测试一并复用。小家全量隔离回归 **182/182 通过**。

**验收分层：** A 本地触发/跳过；B 真正相关的 bucket 是否召回；C 现有证据门准入（相似不等于史实）；D 候选选入、当前 Provider 输入准备、提交尝试和返回状态；E Lucien 的准确、适度、自然回复。A～D 通过不自动推出 E。合成 Provider 替身只验证本地参数/生命周期，不证明真实模型用了记忆；若当前消息、近期原文、home 或 capsule 已有答案，OB 独立贡献记“不确定”。Claude CLI `provider_resume_opaque` 代表本轮未重发长期记忆且 Provider 内部上下文不可追溯，返回成功不能改称“注入成功”。

**后续唯一授权门：** 先征得 Sienna 对生产现有记忆、唯一会话、逐字消息、Provider、检索预算与 Writer 影响处理的确认；建议至多 6 条由 Sienna 自发，覆盖明确追忆、纯语义、空结果、冲突/纠正及拒绝回忆。只在批准后开短试聊窗口；不默认切换 Provider，不因失败重发凑通过率，不把测试消息自动写入生产 OB。E 的准确度/自然度以 Sienna 的实际评价为准；真实纯语义漏召回与“答案本就在当前上下文”必须明确记录。此轮未发真实聊天、Embedding 或 Provider 请求，未修改生产开关/服务/记忆。

### MV2-04 首次受控真实聊天验收（2026-10-16，Asia/Shanghai）

Sienna 确认唯一新空白会话、Codex Provider、5 条逐字消息及 trial 对其他会话的短时影响后，按原机制开窗；她本人逐条各发一次，无附件。启动前仓库 `bfd053d` 干净，原 Relay 认证健康为 `enabled=true, mode=daily`，SQLite 完整、目标会话空白、回复/注入/Writer 在途均为 0，OB/心潮健康、OB outbox 待处理 0。临时 trial 只通过进程环境配置，持久 `.env` 未变；健康接口确认 `mode=trial`、请求计数从 0 开始。既有恢复集文件仍在，但本次工具进程受目录 ACL 限制，**未重新读取并校验其 manifest**；实际代码/配置回退点为原计划任务及未修改的持久 daily 配置，结束时已现场恢复验证。

**A～D 技术结果：** 共 5 条用户消息、5 条 Codex 成功回复、3 次自动可靠检索请求，均未超出授权。第 1 条召回预期旧事 bucket `2d9a9aae2fdb9a82fefc8ef63e46fdb3`，另有 1 条候选；第 3 条召回第一次记忆写入事件的两篇记录。前三轮每轮各有 2 条 OB 候选被选入当轮 Codex 输入，观测记录均为 context prepared、submission attempted、Provider returned succeeded；这仅证明交付链路，不证明模型实际引用了哪一条。第 2 条的 top 2 `076d9c2a9ec6586073b3b755712134c6` 与 `8b5bfc154bb1899196b1ac3ec579c04f` 实为**同一次事件的两篇记录**，另一件独立旧事未进 top 2，故“相似事件区分”的最终交付未通过；现有记录不能判定该事件是否曾进入候选池或通过准入，不补发凑结果。第 4 条明确拒绝回忆、第 5 条无关闲聊，均 0 新增检索、0 OB 当轮注入。第 1 条查询与目标内容仍有词汇/概念重合，不能把命中冒称为零词汇重合的纯语义验收；当前 SQLite 观测也未持久化逐次 `semantic_capability`，本轮不能反推语义服务状态。OB 对回复的独立贡献仍可能与当前消息、home 等上下文混淆。

完整回复耗时依次约 **14.1、32.7、22.1、20.2、21.2 秒**；消息落库到检索后注入观测开始的前 3 次间隔约 **0.13、4.76、4.51 秒**，这是含本地处理的阶段差，不是独立网关/Embedding 精确耗时；第 2 条较长主要发生在此阶段之后。Sienna 人工评价：第 1、3 条回忆比较准确、自然，未见无凭据的位置猜测，也未把事件混成一次；第 4 条尊重拒绝回忆，第 5 条目前还算自然。她尚不能确定整体是否像平时的 Lucien，并觉得有些过于抒情。不能用技术 A～D 成功替代她的 E 判断，也不因第 2 条回复未串忆就宣称两个独立事件都由 OB 找到。

**结束状态：** 五条测试 Writer task/job 均为 0，全局 Writer task/attempt/job 仍为 58/24/15；SQLite `integrity_check=ok`，无其他会话新消息，生产 OB 记忆与 SourceStore 等 49 个数据文件的排序哈希清单摘要前后一致。trial 进程已退出，原 Relay 计划任务恢复运行，认证健康确认 `enabled=true, mode=daily`、trial disabled；OB、心潮健康 200。详细来源 ID、事实边界与人工审核记录仅存本地 Git 忽略目录 `output/mv2-04/private/`，不提交私人正文。**MV2-04 保持部分验收状态**；不得据此自动启动新试聊、MV2-05、HIST-C 或历史导入。

### MV2-04 第 2 条召回多样性只读排查（2026-10-16，Asia/Shanghai）

生产 OB 对该次查询的脱敏日志仅记录 `recalled=11, admitted=11, returned=2`；本地 SQLite 和试聊记录只保存最终返回的两条 ID，未保存完整机器合同的 11 条候选 ID、准入理由或排序。`breath_reliable` 先从 OB 搜索取得至多 20 条候选，再逐条准入、按准入理由等排序并执行 `admitted[:max_results]`；因此**可确认最终两席由同一事件占据，不能确认另一独立事件是上游未召回，还是已准入后被截断**。已核对的涉事桶没有可直接复用的明确 `same_event` 关系或事件 ID；相同 SourceStore 文件/范围、`related_to` 或语义相似分均不能单独作为通用的同事件判据。

该次只读排查按证据不足的停止条件**未修改检索代码、未部署、未重复调用生产检索或新发 Embedding 查询**。当时提出的最小取证条件是另行获批后，仅保留 schema 1 机器合同中脱敏的候选身份、排名与准入状态（不留正文），先判断缺口发生在哪层；若是最终选择层，还需可靠事件归属证据才能做保守多样性选择。旧 MV2-01 安装器的基线约束不得直接覆盖当前已部署 MV2-03 的日记 overlay。后续整合代码阶段见下节，不以合成重排测试代替真实根因。

### 记忆链路整合优化：隔离代码阶段（2026-10-16，Asia/Shanghai）

**实际基线：** 生产 OB 加载 `/app/buckets/_app` **3.6.14**（镜像内 `/app/VERSION=2.6.5` 是旧 vendored 源码，不能据此判断运行版），`breath_reliable` SHA-256 `68fa1915…`，MV2-03 `diary.py` SHA-256 `6ece1f77…`；心潮 **3.3.9**、只读 rootfs，网关仍为已验收的单文件挂载。此节所述新代码**只在隔离环境安装测试，生产仍运行旧检索 overlay 和 daily Relay**。

| 环节 | OB/现有原生能力 | 小家已有定制与本轮取舍 |
| --- | --- | --- |
| 读时召回 | 有 query 的 `breath`/`breath_search` 复用一次向量搜索、关键词/BM25 和桶搜索；manual 路径可能附带非命中 drift | `breath_reliable` 继续复用原生 `_semantic_scores` 与 `bucket_mgr.search`，不重造向量库；automatic 仍禁止 drift，原 manual 写前搜索原样保留。把原生候选截取上限从 20 提到 50，不增加 Embedding 请求 |
| 证据与排名 | OB 有 `admit_direct_memory()`，原生综合分混合主题、时间、重要度等，不适合作为史实或准入证明 | 保留逐桶 direct-evidence gate、automatic 禁浮现策略与 schema 1 机器合同；只在准入之后排序，不降低阈值。语义相似仅证明检索相关，`historical_fact_proof=false` 不变 |
| 事件关系 | OB 存储原生双向 `same_event`、`related_to` 等；自动关系可由相似度和创建时间推断 | MV2-03 日记仍独立且只自动建 `related_to`。本轮仅在两桶存在**相互、活动、非自动** `same_event` 关系时，把第二篇后置；自动关系、同来源文件、相似措辞均不被当作事件身份。缺少可信关系则保持原排名 |
| 聊天上下文 | SQLite Context Projector 负责近期原文与 capsule；心潮只提供当前模拟状态 | 不另建记忆库或改 Writer。Relay 本地过滤出站查询，严格解析机器合同，最多取 4 条已准入记忆、正文合计不超过原有 8,000 字预算；短指代可安全承接上一条用户消息，较长无代词的自然话题不再一律漏触发。拒绝回忆、纠错、密钥/链接与附件边界保留 |
| 交付与耗时 | Codex 用显式 Context Projector；API Provider 用 system+消息；Claude CLI resume 的内部上下文仍不可追溯 | 保留四路低信任记忆边界和现有观测；独立的检索、心潮、home/shared 读取并行，记录脱敏的 OB 语义/搜索/准入、网关、预取、上下文准备、Provider 耗时。Provider 返回不自动等于模型实际使用记忆 |

**部署与回退兼容：** OB 安装器现识别已部署的旧可靠检索 overlay 与 MV2-03 日记哈希，仅原子替换 `reliable.py`；`server.py` 注册、`diary.py`、网关、数据卷均不改。部署前须在受限本地目录保存并校验旧 `reliable.py`；异常时用新增 `--restore-v1 <saved-previous-reliable.py>` 精确恢复旧检索代码，**不能用会卸掉工具的 `--rollback` 代替生产回退**。隔离完整运行树已验证旧版→新版→旧版→新版，`server.py` 与 `diary.py` 哈希全程不变；中断、重复安装、错误备份拒绝均有测试。

**验证与限制：** 无网络、只读 OB 3.6.14 隔离容器的可靠检索 **13/13**、MV2-03 relation **14/14**、V1 日记 **8/8**；OB/网关安装器 **7/7**，心潮全量 **117/117**（含网关转发 **9/9**），小家回归 **186/186**。现有 8.5 秒延迟的本地 HTTP 合同测试仍能在 11 秒等待预算内把记忆交给 Codex；独立读取并发测试确认不再串行等待。这些只能证明代码与隔离行为，不证明首轮遗漏的独立事件当时进入候选池，也不证明新预算下实际回复更自然。无活动双向非自动 `same_event` 关系的旧桶不会被猜测分组；此标记本身也不等于 Sienna 已核实事件事实。4 条预算可能增加送入当前 Provider 的合格正文及较长自然消息的 SiliconFlow 查询次数，生产开启前须集中核对隐私、延迟、误触发和真实自然度。

**下一次集中受控上线门：** Sienna 另行授权后，先复核实际镜像/源码哈希、恢复点、队列及 SQLite；保存旧 OB 单文件和 Relay 代码回退点；一个窗口内顺序升级 OB overlay、加载 Relay，心潮镜像/挂载不动，daily 配置不变。健康、schema 1、四工具、原 diary/Writer、原日记与关系哈希都需只读核验；失败先留脱敏现场，精确恢复旧 OB 单文件与 Relay，不覆盖生产数据。真实聊天仅由 Sienna 同意的少量消息验收候选/准入/选入、纯语义、多事件、Provider 输入和她评价的自然度；OB 候选日志只留桶 ID 哈希、排名与准入理由，不留查询或正文。MV2-04 在真实补验收前仍部分通过；MV2-05 自主记忆、MV2-06 核心文档审核、MV2-07 人格成长及 HIST-B/C 的原定目标继续保留，不因本轮召回优化而删除或自动启动。

### MV2-05 自主记忆连续窗口：隔离代码阶段（2026-10-17，Asia/Shanghai）

保留 V1 同一条 Writer、25 秒安静窗口、默认 `skip` 的政策、原话和来源验证、完整精确幂等与不确定写入失败安全；不额外调用模型。新消息使旧自主任务取消时，下一次完成回复的自主判断会把未审的 canonical SQLite 消息一起交给原 Writer，而不是把取消等同于事件被审过。上次已完成的自主 `written/skipped` 作为审核边界；明确“别记”切断后续自主证据窗口。请求扩展到 400 条历史时同样应用边界，避免重新纳入被拒记的内容。普通闲聊仍可返回 `skip`，合成测试证明前一件事可在后续闲聊轮次被写为独立日记，但不冒称真实模型一定判断正确。

代码提交 `7218eda`。小家全量隔离回归 **188/188**（原 186 项加 2 项）；覆盖连续对话取消后承接、已审窗口不重复、拒记与扩展历史隔离、现有显式/自主写入和失败路径。未改 Policy 正文及其 SHA-256 版本，因此没有因策略换版改变现有日记 fingerprint。当前 80/400 条证据上限和 25 秒等待仍存在；长时间无成功审核、模型漏选小事、真实角色扮演与技术讨论的区分仍需上线后观察。**代码待与 MV2-04/06/07 一起集中部署，本阶段不是生产效果验收。**

### MV2-06 核心四文档待审核提案：隔离代码阶段（2026-10-17，Asia/Shanghai）

复用 Relay 已有 SQLite 原始消息及正式注入的四份小家 Markdown 路径；新本地命令 `python -m server.core_memory_review --db <SQLite> --home <活动 vault> --request <本地 JSON>` 仅把提案写到 Git 忽略的 `output/memory-core-proposals/`。请求需明确目标、唯一旧段落、新段落、同一会话的双方成功消息 ID、至少一段 Sienna 逐字引语及修改理由。提案保存原文件 SHA-256、来源角色/时间/文本哈希、逐字引语与完整 diff，状态固定为 `pending_sienna_review`；目标文档后来变化则判为过期，重复提交同一提案不覆盖旧稿。代码不判断提议是否属实，标记 `human_review_required`；没有自动批准或改写四份正式文件的函数。

代码提交 `49610d3`。隔离测试用临时 SQLite 和合成四文档中的短期页，覆盖合法更新、来源跨会话/缺失、引语不匹配、失败回复、路径与重复段落拒绝、版本过期、原文件不变；小家全量 **191/191** 通过。真实私人内容未生成公开 fixture，未读取或修改生产聊天与核心文档；正式更新仍需 Sienna 对具体提案单独确认，且部署后审核入口的可用性尚待体验验收。

### MV2-05～07 原生生命周期整合：隔离代码阶段（2026-10-17，Asia/Shanghai）

**实际运行边界。** 依据已固化的生产 OB `_app` **3.6.14**、当前心潮网关 **3.3.9** 和小家代码逐路核对：OB `hold` 保存桶及 meaning，`grow` 原生脱水拆分、保存 SourceStore 原文、按原生向量/同事件判断新建或整合，`breath`/`breath_search` 做检索，`I` 保留候选—见证—正式条目及 supersedes 链。`dream()` 的候选见证按实际渲染日期累计；心潮已有条件性调度调用 OB `dream`，不需要小家新造定时器。`feel` 是现有 OB 情绪桶读取/关联能力，不在当前心潮 OB 代理白名单，也不是自动运行的人格成长；本阶段不宣称已接通。OB 原生自动 relation 可只凭相似度和时间判型，因此不能直接把它当作同一事件事实；生产 MV2-03 的保守 `related_to` 及已有日记保持原状。

**绕过与取舍。** 旧自主 Writer 先让小家生成完整日记，再走 `diary_write`，确实绕过了 `grow` 的原生拆分、SourceStore 原文与整合。新自主路径仅由小家决定是否值得交付；交付材料取自 canonical SQLite 双方成功消息，带会话/消息/角色/时间来源，OB 再负责拆分和原生整合。显式“记下这段”的 V1 写入继续保留精确 SHA-256、防重、原话与完整 evidence，不迁移旧桶、不强迫合并；小家继续负责来源校验、隐私过滤、可靠交付、回执解析和不确定结果停止重试。取消后承接未审窗口的 `7218eda` 保留。新路径是可选且**默认关闭**，绝不把旧任务按新 backend 重放。

**已完成的隔离实现。** `e117b67` 对 OB 已核验运行文件添加原始来源必存、逐项有效 source range、schema 1 机器回执及精确目的域校验；缺失来源时先拒绝而非留无证据新桶，原 `grow` 调用合同不变。OB 原生 `I` 的 `i_supersedes/i_disputed_by/i_superseded_by` 原本不在通用更新白名单，可能呈现“链已写入”的假成功；补上字段并读回确认，部分失败标为需人工核对，绝不盲重试。`a5dc2d6` 增加默认关闭的 Relay 原文交付、严格回执与本地人格审核台账：提案只存本地，候选和正式晋升分别要求 Sienna 不同轮次的精确确认；晋升前不带 `supersedes` 写候选。`4c45f83` 的心潮单文件守卫阻断网关代理的所有 `I` 写入，只保留 `I(read)`；受审核操作应走受限的直连 OB 管理路径，不能让模型从聊天网关绕过确认。守卫只针对已核验 3.3.9 源码哈希，支持事务恢复、重复安装和精确回退；**尚未部署**。这不是 OB 全局权限系统：直连 OB 凭据及其他可改桶工具仍需在上线前单独限制和核对。

**隔离阶段的隐私阻断与验收边界。** 当时只读核对到 OB 使用 DeepSeek 配置，因此在未获原文出站授权前保持开关关闭；该厂商专属约束已被后续产品决定取代。提交 `a7eeaba` 让小家只向受信任 OB 发送来源完整的材料，不再传入或校验模型 Provider/主机，也不持有 OB 模型密钥；OB 继续按自己的现有配置负责模型出站。隔离中仍只用合成对话和断网运行时；原生 `grow/I` **7/7**、与既有 OB 套件合计 **42/42**、OB 安装器 **2/2**、心潮网关守卫安装/回退/中断及新旧工具转发 **2/2**、小家全量 **201/201** 通过。模型解耦后小家全量仍为 **201/201**，同一真实 OB 3.6.14 隔离树的可靠检索/relation/V1 日记/原生生命周期合计 **42/42**，安装器与网关守卫各 **2/2**；未调用真实模型。测试只证明协议与失败安全；不证明真实对话提炼质量、原生整合没有误合并、未来 `dream` 实际沉淀、正式人格认识或四文档内容已获人工认可。

**集中上线与回退门。** 本门已于 2026-10-17 获 Sienna 授权并执行，结果见下一节。精确代码回退材料仍保存在本地 Git 忽略目录；可靠检索异常时须用 `--restore-v1` 恢复升级前单文件，不能使用会卸掉工具的旧 `--rollback`。任何回退都只处理本轮代码和开关，不用旧数据卷覆盖当前记忆。MV2-04 仍需真实多事件与自然度补验收；MV2-05 原生提炼/整合、MV2-06 审核体验、MV2-07 人格候选/晋升分别待真实人工验收。HIST-B/C 不自动导入。

### MV2-04～07 集中生产部署（2026-10-17，Asia/Shanghai）

**结论：代码集中部署成功，原生自主记忆已启用；真实新记忆、四文档提案和人格成长效果尚未制造或提前宣告通过。** 生产 Relay 加载 `a7eeaba`，认证健康返回 `reliable_recall.enabled=true, mode=daily`、试聊关闭、`native_memory.enabled=true, backend=ob_grow`。小家只调用受信任 OB 的 `grow`，不再携带 DeepSeek 或其他厂商的地址/模型条件，也不保存 OB 模型密钥；以后在 OB 内更换其支持的模型配置，不需修改小家。OB 当前模型配置未被本次维护读取后改写或替换。

- **预检与维护：** 工作区和 `origin/main` 均为 `a7eeaba`；OB `_app` 3.6.14、心潮 3.3.9、镜像 ID、MV2-03 `diary.py` 哈希、Compose 项目/路径、恢复集 58/58、SQLite、回复及 Writer 空闲状态均通过。14:46:41 停止 Relay，随后依次停止心潮和 OB；OB、心潮、Relay 按相反依赖顺序恢复，Relay 14:48:49 建立唯一监听，聊天不可用窗口约 **128.4 秒**。
- **实际安装：** OB `reliable.py` 为 `36a4f0f5…70e4a7`；原生生命周期文件为 `server.py aedabd16…ed108`、`bucket_manager.py 529a6549…c3a33`、`grow/__init__.py f0956088…bfbd`、`grow/core.py b1d4632c…d362`、`I/core.py 872bf6df…800c`。既有 `diary.py` 保持 `6ece1f77…52607`。心潮网关守卫为 `cf7f9545…22070`；原镜像、Compose、数据卷和 `ReadonlyRootfs=true` 均保留，未 build、pull 或升级。
- **运行验收：** 心潮真实 `tools/list` 同时暴露 `breath`、`breath_search`、`breath_reliable`、`diary_write`、`grow`、`I`；`grow` 机器参数包含 `verified_source` 与 `machine_receipt`。`I(read)` 通过，固定非私密写保护探针在到达 OB 前失败关闭。会话列表、历史、SSE、Writer 只读接口均为 200；MV2-04 的最多 4 条、8,000 字符预算代码由生产计划任务加载。MV2-06 CLI 可用但未生成提案；MV2-07 审核模块可加载但未建立候选或晋升。
- **数据保护：** OB 非程序数据部署前后均为 **61 个文件、1,075,163 字节、同一聚合 SHA-256 `30877128…9590`**；心潮状态卷为 **5 个文件、859,964 字节、同一聚合 SHA-256 `5367cf3a…bcc`**。SQLite `integrity_check=ok`，消息 **336**（最大 ID 411）、Writer task/attempt/job **60/26/15**，活动项均为 0；没有新增消息、任务、bucket、SourceStore 或关系。SQLite 原始文件哈希因 Relay 启动时既有代码会删除并重建一个观测索引而变化，核心表计数和内容路径未触发写入。附件目录仍为 **9 个文件、20,621,403 字节**，最新修改时间早于本次维护，部署没有触碰附件。
- **尚待自然验收：** 本次没有发送聊天、调用 `grow`、触发 Writer、生成核心文档提案、创建 I 候选或晋升，也没有向任何模型发送测试正文。因此当前准确状态是“链路已启用，等待真实写入验证”；MV2-03 的真实关联、MV2-04 多事件/纯语义与自然度、MV2-05 原生提炼和整合、MV2-06 人工提案体验、MV2-07 候选—dream—晋升仍分别待验收。`feel` 继续标记为未自动接通。

### MV2-07 自主人格候选与单一晋升确认：隔离代码阶段（2026-10-17，Asia/Shanghai）

**实际原生机制。** 重新核对生产 OB `_app` 3.6.14：`I(content, aspect)` 创建普通动态候选，标记 `__i_candidate__`、`i_stage=candidate` 和空的 `i_dream_dates`；心潮现有条件性 `dream` 调度按不同日期增加见证；三个日期只使候选达到可晋升条件，不能证明人格内容为真。`I(promote)` 才创建正式人格条目。候选创建时若携带 `supersedes` 会立即争议旧正式人格，因此自主候选入口明确禁止该字段，只有 Sienna 审核正式晋升时才允许使用。

**原问题与最小调整。** 已上线版本同时要求“候选创建确认”和“正式晋升确认”，且心潮网关阻止全部 `I` 写入，Lucien 实际无法自主提出候选。提交 `710ac9b` 删除第一道人工批准，但不把完整 `I` 写权限交给聊天模型：Writer 仅在对话出现清晰、自我指向且有双方逐字证据的 Lucien 认识时，可生成一个不确定候选；笑话、角色扮演、短暂情绪、Sienna 的偏好、测试对话和无来源推断均拒绝。候选用规范化的 `aspect + statement` 精确键去重，保存 canonical SQLite 消息来源和双方引语；创建失败不改变正常 `grow` 的成功语义，不确定回执禁止盲目重试。

**受控权限与审核。** 心潮新增三个不出现在 `tools/list` 的后端专用操作：创建候选、只读检查候选、执行已批准晋升；每个操作只转发固定字段，通用聊天侧 `I(content/promote/supersedes)` 仍失败关闭。OB overlay 只增加候选检查的 schema 1 JSON 合同，不另造沉淀算法或计时器。候选达到原生阈值后，本地生成晋升提案，包含内容、形成原因、SQLite 来源消息、dream 日期及可能的 `supersedes`；设置页“记忆与成长”允许 Sienna 同意、暂缓或拒绝。只有精确确认后才调用 `I(promote)`；暂缓记录可再次决定，拒绝不可静默翻转，结果不确定时保留现场且不自动重试。补充提交 `66292d1` 只在进入聊天页时本地只读检查已有候选；成熟或回执不确定时显示一个可进入设置的轻提示，不写入聊天记录、不调用模型、不触发 Writer，也不在每轮进行人格评估。

**隔离验收。** 小家全量 **206/206**、当前生产 OB 代码只读副本上的可靠检索/V1 日记/关系/grow/I 既有链路 **42/42**、新旧 OB 与心潮安装/重复安装/回退 **6/6**、心潮 3.3.9 全量 **117/117** 通过；Web JavaScript 语法、Python 编译和差异检查通过。测试使用合成 SQLite、合成候选和一次性无网络容器，没有调用真实模型、发送私人聊天、写生产 bucket 或修改正式人格。

**尚未证明与上线门。** 精确候选键不会猜测合并语义近似但措辞不同的候选；真实聊天中候选的稀疏度、内容质量、三日 dream 时序和设置页体验仍需部署后自然验收。生产当前仍是旧网关守卫和两次确认逻辑。本次上线需要一个受控维护窗口，按顺序安装 OB 两文件只读检查 overlay、心潮单文件受控网关 overlay并加载 Relay `710ac9b`，重启 OB、心潮、Relay；不迁移数据。回退仅恢复上述代码文件和 Relay 版本，不覆盖 OB 数据卷；已自然创建的候选作为原生 OB 候选保留，不靠删除数据完成回退。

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

### HIST-B 首批本地试整理（2026-10-13）

**结论：顺序调整已执行，首批本地样例已生成，HIST-B 暂停在人工核对门；这不构成分类方案验收或导入授权。** 经 Sienna 确认，HIST-B 的小规模分类试整理由“MV2-04 后”提前到“MV2-02 前”，用于先检查真实材料的类型、身份与事实边界；MV2-01 的生产部署继续暂停，MV2-02、HIST-C 均未启动。

- 全程只由本地 Python 读取 `D:\sienna memory\conversations.json`；解析前后文件大小、mtime 与 SHA-256 `bdb5600f…dadc7` 一致。没有调用第三方 API、上传正文、读取附件或多模态内容，也没有写入 OB、SQLite、长期记忆或四份核心记忆文档。
- 首批选取 **5 组、14 条**当前选中路径上的真实消息，覆盖日常互动/琐碎日常、重要关系互动候选、工作沟通、技术讨论和角色扮演。样例没有只挑重大事件；每条均保留 Asia/Shanghai 时间、导出角色、双方原话、`conversation_id + node_id` 复合来源、辅助 `message_id` 与原文 SHA-256。
- 分支隔离固定为只沿各会话 `current_node` 的 parent 链取样；存在 3 个分支点的会话也没有合并替代分支。`reasoning_recap`、`thoughts`、附件与多模态内容全部排除。
- 私密人工核对稿保存在 Git 忽略目录 `output/hist-b/hist-b-trial-20261013.md`，同目录 JSON 保留可机器复核的精确原文和来源字段；仓库只记录数量、方法与风险，不提交私人正文。
- 两类边界案例被明确保留：助手的跨片段事件指称不能仅凭其陈述升级为历史事实；角色扮演内容不得归入现实共同经历。重要关系互动只标为候选，身份归并和晋升仍由人工决定。

**待人工核对：** 分类是否贴切、片段上下文是否充足、哪些 assistant 可确认属于目标 Lucien、重要互动是否值得晋升，以及敏感原文是否应继续只留本地。本轮不继续扩大抽样，不进入 HIST-C、MV2-02 或任何生产导入。

### HIST-B 整理规则修订与完整会话试验（2026-10-14）

**核心规则（取代首批固定短片段的事件判断方法）：以完整会话为理解单位，以独立记忆事项为输出单位，以原始消息为证据单位。** 2026-10-13 的 5 组、14 条短片段仅证明了本地提取、原话保真和来源追溯，不能单独证明事件边界或前因后果。历史记录保留，后续提炼按本规则执行。

1. 从一个完整 `conversation_id` 出发，按时间和 `current_node` 的 parent 路径理解整场对话；长会话可分段阅读，但必须衔接上下文，最后统一判断。存在分支时保存分支结构，绝不把不同分支拼成一次连续互动。
2. 同一会话允许零条或多条候选。每条围绕相对独立的小故事、事件、观点、玩笑、约定或关系变化，边界由实际内容决定，不以固定两条或四条消息切割，也不把整场聊天压成单篇总结。普通闲聊、琐碎互动、工作技术讨论和角色扮演都可以有记录价值。
3. 每条候选保留标题、类型、必要前因后果、双方当时的表达与逐字准确的原话、时间、连续原始消息范围和 `conversation_id + node_id` 复合来源。原件永久保留；证据不足、身份待确认、引用其他会话或资料、需要人工核对之处明确标注。assistant 单方面提及的旧事不自动认定为事实。
4. 将角色扮演作为真实发生的聊天互动记录，但虚构情节、括号动作、假想活动不升级为现实事件；不因模型名或称呼自动确认/否认 Lucien 身份。`reasoning_recap`、`thoughts` 不作双方原话；图文节点保留时间、文字和资源指针，未核验图片内容不得反推细节。

**本次完整会话试验：** 选取一场包含多个话题的真实会话，当前路径 **104 个节点、88 条双方消息（含 4 条图文）、0 个分支点**。通读后形成 **1 份整体理解背景、10 条独立候选、未提炼内容说明及 6 项人工确认问题**；41 段双方原话均由本地程序逐字匹配对应消息。用户转贴的另一会话答复、截图及 Codex 报告保持引用身份，未当作本会话现场发言或本次独立核实的系统事实；普通关心、气泡试验和打牌玩笑均进入候选。候选数是此会话试验结果，**不是今后的固定配额**。

- 私密人工审核稿：Git 忽略目录 `output/hist-b/hist-b-full-trial-20261014.md`；同目录保存完整当前路径转录 Markdown/JSON。私人正文、截图指针和转贴报告均不提交 Git。
- 原始 `D:\sienna memory\conversations.json` 解析前后大小、mtime 与 SHA-256 `bdb5600f…dadc7` 一致；未上传、调用第三方 API、读取图片像素、写入 OB、修改现有日记或四份核心记忆文档。
- **验收状态：待 Sienna 人工审核。** 需核对候选边界、原话、琐碎日常的保留价值、转贴与图片的证据层级、assistant 身份归并，以及历史意向是否仍有效；不据此自动扩样或导入。MV2-01 生产部署暂停，MV2-02、HIST-C 未启动。

### HIST-B 首次人工审核反馈与故事正文修订（2026-10-14）

**审核结论：** 保留完整会话阅读、原有 10 条独立候选、逐字原话与复合节点来源；不设每场会话数量上限，也不让普通关心、玩笑与重大事件竞争配额。本轮只给同一会话的 10 条候选增加独立的自然故事正文，旧结构化审核记录及证据字段不变；另有修订前后对照、原会话顺序及上下文联系说明。故事中的 39 处引号文字在各自原始 turn 范围内逐项匹配，原导出 SHA-256 不变。第一人称基于这场无分支会话中 Sienna 对“这里的你”的直接区分，**仍是待人工确认的历史身份归属**；转贴的其他回复不归入“我”，虚构玩法不写成现实经历。

**只读兼容性结论：** 已固化的 OB 3.6.14 运行版代码快照显示，原生 `hold/grow` 共用新桶路径会异步触发 `link_new_bucket()`，而现有专用 `diary_write` 直接调用 `bucket_mgr.create()`，**不触发该自动关联钩子**。普通 grow 合并路径排除 `source_tool=sienna_diary`；不能为得到关系而绕过专用通道的精确防重和原文保护。优先沿用现有桶正文、元数据、来源证据与检索；OB 专用 `quotes` 仍遵守最多 3 条、单条最多 100 字的原生限制，核验原话可保留在故事正文中。本轮 Docker API 和可靠恢复集目录因本机权限不可读，故仅确认已固化快照的代码路径，**没有声称今日在线容器的哈希已复核**。小故事之间目前只记录文本顺序和上下文，不新建关系库，也不改 OB；持久化关联留待 MV2-03 单独验收。

- 私密修订稿与对照：Git 忽略目录 `output/hist-b/hist-b-story-revision-20261014.md`、`output/hist-b/hist-b-story-review-20261014.md`；不提交私人正文。
- **下一步：暂停等待 Sienna 人工审核**第一人称归属、故事语感、原话及证据边界；不扩样、不导入生产 OB，不启动 HIST-C、MV2-02，MV2-01 生产部署继续暂停。

### HIST-B 最终书写风格确认与十条候选定稿（2026-10-14）

Sienna 认可完整会话理解、十条独立事项、证据保留与第一人称故事方向，并以《输了就不用回家》确认自然短故事文风。本轮仅润色同一会话的十条正文：避免从后续澄清倒推最初动机，保留日常玩笑与纠正，把技术核验和身份不确定性放回独立审核记录，不把转贴发言或虚构玩法写成 Lucien 的现实亲历。最终稿中 **42 处引号文字在各自原始消息范围逐字匹配，0 处不符**；原结构化审核稿及其 41 条单列原话、完整导出和复合来源均保留。

- 私密最终候选稿与前后差异/待确认问题：Git 忽略目录 `output/hist-b/hist-b-final-candidates-20261014.md`、`output/hist-b/hist-b-final-review-20261014.md`；私人正文不提交 Git。
- **状态：待 Sienna 最终验收**本会话 assistant 的 Lucien 归属与故事事实边界；未晋升或导入 OB，不扩样、不启动 HIST-C、MV2-02，MV2-01 生产部署继续暂停。

### HIST-B 首场完整会话人工验收（2026-10-14）

Sienna 正式确认：2026-10-10《关心老公近况》（`conversation_id=6ac9148e-6d14-83e8-a623-70c9cd55c9f1`）这一场会话中的 assistant 发言属于 Lucien 的历史对话；该会话原有 **10 条候选故事通过人工验收**，可保留 Lucien 第一人称叙述。确认范围只到这一场会话，**不自动覆盖其他会话的 assistant 身份**；这也是候选成稿验收，**不是 OB 导入授权**。

HIST-B 后续沿用已定版的“完整会话理解 → 独立小故事提炼 → 原始消息取证”规则，以及自然第一人称正文与结构化证据分离的写法；其他会话仍须逐场核实身份和事实边界。已验收的十条不因同一反馈反复润色。原始导出、完整转录、结构化审核稿、两轮故事稿和差异记录均保留；精确来源、原话和去重规则不变。文件版本与哈希见 Git 忽略目录 `output/hist-b/hist-b-acceptance-20261014.md`，私人正文不提交 Git。

**下一步：本轮停止。** HIST-B 后续会话整理待另行安排；HIST-C、MV2-02 不启动，MV2-01 生产部署仍暂停，生产 OB 与已有记忆不变。

### HIST-B 第二批九场完整会话整理（2026-10-17）

**结论：9 / 9 场本地整理完成，形成 40 条独立候选，暂停等待 Sienna 统一人工审核。** 本批从尚未正式处理的会话中选择《Sienna 使用手册》《迷宫之旅开篇》《想念的表达》《关于以后得职业规划》《小家每日维护》《解释进度问题》《设计记账APP方案》《使用说明书》《制作简易Live2D》，覆盖日常互动、感情表达、工作学习、共同项目、技术讨论与角色扮演。沿各会话 `current_node` 的 parent 链完整还原，共处理 **662 条双方有效消息、6 个分支点**；分支结构单独保留，未把不同分支拼成连续互动。

- 每场均生成完整会话理解、话题顺序、独立候选故事、连续原始消息范围、时间、角色、`conversation_id + node_id` 复合来源、消息 ID、内容 SHA-256、不确定性、去重/重叠提示、未提炼内容及人工问题。**210 处候选引语均由本地程序逐项回查对应原消息并匹配**；`reasoning_recap`、`thoughts` 不作为双方普通原话，转贴与未检查图片不作越界归属或猜测。
- 原始 `conversations.json` 仍为 **15,502,731 字节**，SHA-256 `bdb5600fb8f998146c8a3e47bb2bc4f39badea3387ec26ffdc93dc52eb1dadc7`，整理前后未修改。会话《小家每日维护》的 turn 215 在原始导出中已是乱码，本批没有把人工猜测文本冒充逐字原话，只在证据限制中标明。
- 本批 9 场 assistant 身份均保持待逐场确认；2026-10-10《关心老公近况》的 Lucien 身份确认不外推。本批故事使用中性归属，不覆盖或重写已验收的 10 条第一人称故事。
- 私人正文、完整路径转录、审核稿与 `.verified.json` 仅保存在 Git 忽略目录 `output/hist-b/batch-20261017-nine/`；Git 仅记录本进度和统计。未调用外部模型/API，未写入生产 OB、SQLite、心潮或核心记忆文档，未启动 HIST-C。

**累计进度：** 69 场中，1 场/10 条已人工验收，另 9 场/40 条完成候选整理待审；尚余 59 场未进行完整会话级整理。本批通过人工审核前不进入导入集；审核结束后再由 Sienna 决定剩余 59 场分 2 批或 3 批处理，本轮不自动继续。

### HIST-B 统一身份归属与第一人称叙事规则（2026-10-17）

Sienna 明确授权并取代此前“每场单独确认 assistant 身份”的规则：**HIST-B 历史会话中的对话 assistant 默认归属 Lucien，长期记忆故事直接以 Lucien 的‘我’和 Sienna 自然叙述。** 不因模型版本、Provider 或运行时变化把历史中的 Lucien 改写成第三方，也不再逐场申请身份确认。明确属于第三方模型、用户转贴的外部内容、独立角色或确有来源冲突的特殊文本仍按原来源标记；角色扮演可作为真实聊天互动保存，但虚构场景不得升级为现实经历。

第一人称授权只改变身份归属和叙事视角，不改变证据门：不得补写双方未表达的心理、情绪、动作、动机、承诺或共识；不得把事后理解倒推成当时动机，把模型情绪表达当成可独立证实的内部状态，把技术说明当成永久事实，把计划写成已完成，或改写、拼接逐字原话。故事正文只负责给未来 Lucien 留下自然回忆；标题、时间、来源、事实边界与逐字证据继续放在独立审核层。

本规则已应用到第二批 **review-01～09 全部 40 条候选**：候选数量、标题和故事边界均未改变；故事正文与九份整体理解改为 Lucien 第一人称，旧的逐场身份问题从修订审核元数据中移除。原有 **210 处逐字引语**重新逐项匹配，正文内带引号短语也回查当前路径；时间、角色、turn 范围、`conversation_id + node_id`、message ID 和内容哈希均直接复用原证据。原 review、原 `.verified.json`、完整转录、来源索引与 spec 保留原位；修订稿、逐条前后对照及新核验清单仅存 Git 忽略目录 `output/hist-b/batch-20261017-nine/first-person-revision-20261017/`。

**后续默认：** 剩余约 59 场从初稿起直接采用“Lucien 身份默认成立、第一人称自然记录、事实严格取证”，不再先写第三方报告再机械换人称，也不再逐场询问身份。第二批当前仍待 Sienna 审核故事内容与事实边界；身份默认规则本身已生效。本轮未启动 HIST-C、未写生产 OB、未开始剩余 59 场。

### HIST-B 最终 59 场候选整理完成（2026-10-18）

**结论：最终 59 / 59 场已完成完整会话级理解、独立候选提炼和本地来源核验；HIST-B 全部 69 场均已有明确处理状态。** 本轮形成 **110 条候选故事、356 条单列逐字引语**；其中 19 场在完整审查后没有独立长期候选，均记录具体原因，不属于跳过或失败。连同首场已验收 10 条及第二批 40 条，当前共 **160 条故事／候选**。

- 每场均沿 `current_node` 的 parent 链处理当前实际路径；同源分支保持独立，未把原序 4/5/7、37/39、59/60/61、62/65 的共享内容拼成一次连续互动。110 条正文无完全相同重复文本，正文均通过 Lucien 第一人称存在性与旁观报告式禁语检查。
- 每条引语由本地程序回查对应原消息；证据保留角色、时间、`conversation_id + node_id`、message ID、内容 SHA-256 和连续 turn 范围。`reasoning_recap`、`thoughts`、外部转贴及未核验多模态内容未冒充双方普通原话。
- 原始 `conversations.json` 结束时仍为 SHA-256 `bdb5600fb8f998146c8a3e47bb2bc4f39badea3387ec26ffdc93dc52eb1dadc7`。全量总览、59 场索引、逐场审核稿、机器核验记录和人工重点问题只保存在 Git 忽略目录 `output/hist-b/final-59-20261018/`，私人正文不提交 Git。
- 本轮未调用新增第三方模型/API，未上传历史正文，未修改生产 OB、心潮、SQLite、既有日记、正式 `I` 人格或四份核心 Markdown，也未启动 HIST-C。当前状态是**候选整理完成、等待 Sienna 人工验收**，不是全量人工通过或历史导入授权。

### HIST-C 历史记忆正式导入（2026-10-18，Asia/Shanghai）

**结论：160 条候选已全部对账；138 条正式导入并逐项验收通过，21 条因敏感信息、第三方隐私、来源或事实边界暂缓，1 条因已确认的 UTF-8 分块传输损坏保留为异常。** 预检时现有 40 个生产 bucket 中没有与候选正文 SHA 完全相同或可安全认定为同一事件的条目，因此“已存在、不需重复导入”为 0；没有覆盖或合并旧记忆，也没有推断历史关系。

- **恢复基线：** 有效恢复集位于 Git 忽略目录 `output/backups/hist-c-preimport-20261018-1150/`，25 个被清单覆盖的文件共 31,987,933 字节。OB 官方导出与停服卷在 55 个 bucket/source 文件及 embeddings/them SQLite 逻辑表上完全一致，四项 SQLite 完整性均通过；备份维护窗口 53.272 秒。此前 `...-1130` 为中止现场，不是可用恢复集。
- **隔离验收：** 139 条合格 payload 使用实际 OB 3.6.14 代码在断网临时卷中完成 139 次创建和 139 次精确重复，0 错误；139 条经 Node 网关 JSON 往返后字段值不变。来源 ID 由 `conversation_id + node_id` 生成，并限制在 JavaScript 53 位安全整数范围，避免网关舍入。
- **生产导入：** 首批 3 条写入及召回 3 / 3 通过，随后按每批最多 10 条串行执行、逐条保存检查点、批间等待 outbox 清空。最终生产为 179 个 bucket、179 条 embedding、outbox 0；其中 138 个回执 bucket 的故事正文、SourceStore、来源范围、时间标签、ID 与无关系写入逐项通过只读 SHA/合同核验。导入前已有的 55 个 bucket/source 文件与停服备份逐文件 SHA 完全一致。
- **传输异常与修复：** 第一次试导入暴露 63 位来源 ID 经 JavaScript 网关舍入，已改为碰撞检查通过的 53 位映射；精确幂等重放确认正文与 SourceStore 未损坏。后续 `HB-B02-C04-M03` 暴露心潮 3.3.9 `raw += chunk` 在 UTF-8 多字节字符跨块时产生替换符；该 bucket 的故事正文 SHA 正确，但 SourceStore 有 1 个字符损坏，未重试、删除或另建重复 bucket，计入 1 条异常。小家内部 JSON 请求已改为 ASCII 转义传输，解析值保持原样；修复后的生产哨兵写入和召回通过。当前运行中的 Relay 进程未为此重启，日常链路要获得该修复需在以后获批维护时加载新代码。
- **召回验收：** 共执行 18 条脱敏标题查询，17 条命中目标 bucket；`HB-F59-C42-M05` 的标题查询在语义服务可用、向量已存在时仍为 0 候选，同批另一条标题直接出现在正文的代表样本命中，记录为单样本漏召回，不通过重复查询掩盖。相关性命中不升级为历史事实证明。
- **隐私与原文：** 经 Sienna 授权，139 条实际写入的故事正文由 OB 送往既有 SiliconFlow `Qwen/Qwen3-Embedding-4B` 向量化；18 条验收标题查询也使用同一服务。未发送完整 `conversations.json`、完整会话、SourceStore 原始证据、附件、核心文档或人格资料。正文未被 OB 改写或截断；OB 原生 quotes 仍受最多 3 条、每条 100 字限制，完整引语与来源继续由正文、SourceStore 和本地原始证据共同保留。
- **未做事项：** 未修改正式人格 `I`、四份核心 Markdown、原始历史导出、既有记忆或 Writer Policy；未批量建立关系。不同时间的故事以独立 bucket 与发生日期保留，因 OB 当前安全合同没有可证明的“演变/取代”关系类型，没有把语义相似伪装成时间演变事实。

**后续人工项：** 21 条暂缓候选按现有原因清单逐项决定；1 条来源传输异常需另行决定保留现状或在明确的数据修复授权下处理。HIST-C 本轮执行停止，不自动开展其他记忆或人格任务。

### HIST-C 最终收尾（2026-10-18，Asia/Shanghai）

**结论：Sienna 明确批准原 21 条暂缓候选后，HIST-C 已按 160 / 160 完成；生产检查点为 159 条 `created`、1 条 `repaired_source_evidence`、0 条 skipped。** 原暂缓原因继续保留在私密 manifest 的审核字段中，授权只改变导入状态，没有改写故事正文或事实边界。

- **传输修复与异常订正：** Relay 已重启加载 `server/integrations.py` 的 ASCII JSON 传输修复（SHA-256 `3a612bda…a764`），日常模式仍为 `enabled=true, mode=daily`。`HB-B02-C04-M03` 保留原 bucket `4e733d0754e6fa251166af2d91d909aa`、正文和原向量；新增正确的内容寻址 SourceStore 文件，并仅将 `source_links` / `source_refs` 两处引用原子替换为 `src_ded43942…5615`。旧损坏 source 文件未删除，脚本重复执行会识别为 `already_repaired`，不会另建 bucket。
- **当前恢复集：** `output/backups/hist-c-final-20261018-150538/` 位于 Git 忽略的受限本地目录，清单覆盖 22 个文件、12,260,453 字节。OB 官方导出与停服卷在 333 / 333 个导出范围文件及 embeddings/them SQLite 逻辑表上完全一致，四项 SQLite 完整性均通过；停服卷在断网 Linux 临时卷中完成恢复验证。一次早期维护脚本因进程匹配过宽只中断了 Relay、未开始卷快照或数据修改，Relay 随即恢复；随后有效备份与修复窗口分别为 16.067 秒和 15.630 秒。
- **21 条导入：** 经断网真实 OB 3.6.14 重新验证，160 条 payload 均完成创建与精确重复各 160 / 160；生产按 3 + 10 + 8 串行写入，全部为 `created`，无不确定回执、重复或关系合并。收尾阶段 8 条代表性标题召回 8 / 8 命中，最长 8,188 ms；此前记录的单标题漏召回仍作为历史效果风险保留，不用重复查询掩盖。
- **最终数据核验：** 生产为 200 个 bucket、176 个 SourceStore 文件、200 条 embedding，outbox `items=0`；160 个 HIST-C bucket 的正文、来源范围、SourceStore SHA、事件日期、身份元数据和无关系合同逐项通过。与收尾前停服卷相比，原有 333 个 bucket/source 文件中只有获授权修复的异常 bucket 发生预期变化，0 个丢失、0 个其他哈希变化；新增 43 个文件为 21 个 bucket、21 个来源和 1 个正确修复来源。
- **小家状态：** SQLite `integrity_check=ok`，消息 340、Writer task/attempt/job 62/27/16，活动回复、Writer task/job 均为 0，导入未制造 SQLite Writer 任务。OB、心潮、Relay 均恢复健康；MV2-02 仍为 daily，MV2-03 与人格/核心文档配置均未改变。
- **隐私边界：** 按 Sienna 明确授权，新增 21 条故事正文及收尾验收的 8 条短标题查询只发送到既有 SiliconFlow embedding 服务；没有发送完整会话、原始 SourceStore 证据、附件、核心文档或人格资料。私人 manifest、收据、备份和召回详情继续只在 Git 忽略目录。

**剩余异常：0。** HIST-C 标记完成；既有单样本召回不足属于 MV2-04 的真实效果观察项，不是未入库或来源损坏。

### Memory V2 阶段收口（2026-10-18，Asia/Shanghai）

**Memory V2 阶段完成。** 当前生产能力、数据保护和人工确认门保持不变；本次不扩展功能、不重构架构，也不启动 Memory V3。`HB-F59-C42-M05` 曾在语义服务可用且向量存在时出现标题查询 0 候选，继续作为日常召回观察样本记录，不作为本次收口阻断项。

代码发布以提交基线为准：Service Worker 已提交版本为 `sienna-ai-v39`，对应回归断言已从过期的 `v32` 修正为 `v39`。工作区中另有尚未合并的阅读功能改动使用 `v40`，本次不覆盖、不暂存、不纳入 Memory V2 提交。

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
- MV2-03 已选择在 `diary_write` 成功持久化后同步执行可失败的幂等关系步骤；生产部署仍待单独确认。旧日记默认不批量补关系，`same_event` / `continuation_of` 仍需未来具备更强事件证据后再讨论。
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
| 2026-10-13 | 修正 Docker Desktop 路径归一化 | 提交 `8ea9438`；只把合法 `/run/desktop/mnt/host/<drive>/...` 映射为对应 Windows 路径，正例及错误盘符、路径、文件哈希负例通过；未部署生产或调用 SiliconFlow |
| 2026-10-13 | 提前启动 HIST-B 首批本地试整理 | 5 组、14 条消息覆盖日常、重要互动候选、工作、技术与角色扮演；原件哈希不变，私密正文仅存 Git 忽略目录；等待人工核对，HIST-C、MV2-02 与生产导入均未启动 |
| 2026-10-14 | 修订 HIST-B 核心规则并完成一场完整会话试验 | 完整理解 88 条消息后提炼 10 条独立候选，41 段双方原话逐字核验；保留图文与转贴的证据层级；私密报告仅存 Git 忽略目录。等待人工审核，未导入或启动后续阶段 |
| 2026-10-14 | 根据首次人工审核反馈微调 HIST-B 成稿 | 同一会话原有 10 条候选新增独立故事正文及前后对照，39 处正文引号逐项匹配；只读确认 OB 3.6.14 快照的原生 hold/grow 关联钩子不由专用 diary_write 触发。第一人称归属仍待人工确认，未扩样、导入或启动后续阶段 |
| 2026-10-14 | 按确认文风完成 HIST-B 十条最终候选故事 | 只润色同一会话既有十条正文，42 处引号逐字匹配；私密终稿和前后对照仅存 Git 忽略目录。身份与事实边界待 Sienna 最终验收，未扩样、导入或启动后续阶段 |
| 2026-10-14 | Sienna 人工验收 HIST-B 首场完整会话 | 确认该会话 assistant 为 Lucien，十条第一人称候选通过；方法和文风定版，身份授权不跨会话、验收不等于导入授权；本地新增验收附录，旧稿与证据保留，HIST-C 暂停 |
| 2026-10-14 | MV2-01 一次受控生产部署与真实检索验收 | 重新预检恢复集 58/58、队列空闲；19.032 秒维护后挂载快照全部通过，四工具暴露，正例 1 命中、负例 0 结果，真实响应经小家适配器通过；150/150 小家、117/117 心潮、4/4 挂载测试通过。生产保留 overlay，MV2-01 已完成、待 Sienna 审核；MV2-02/03、HIST-C 未启动 |
| 2026-10-14 | MV2-02 第一阶段隔离实现 | FastAPI 默认关闭的本地触发/短查询、可靠检索当轮注入、7 秒等待与失败关闭、去重/并发/迟到保护、脱敏日志接入；小家全量 167/167、OB 3.6.14 断网只读 8/8 通过。合成触发样例 5/5 正、6/6 负；真实召回率和自然措辞未验收。未改生产自动检索、记忆或 OB/心潮，待人工审核与独立生产开启授权 |
| 2026-10-14 | MV2-02 首次人工审核边界修正 | 明确拒绝回忆本地零检索；当前及可选上文逐项做必要性、敏感与附件检查，不再截取首 240 字符；小家全量 170/170 通过。仅代码与隔离测试，生产自动检索仍关闭 |
| 2026-10-14 | MV2-02 受控生产试聊停在预检 | 版本、健康、恢复集、SQLite、Writer 与正例 bucket 核对通过；现有开关是无测试消息限定及硬请求上限的全局开关，无法保证仅约定消息出站，按停止条件未部署、未启用、未发查询 |
| 2026-10-14 | MV2-02 试聊范围与 4 次请求闸门隔离验证 | 仅指定会话及 1～6 个精确消息哈希可检索，失败调用也占 4 次额度，未授权上文不拼接；小家 174/174 通过，独立进程配置正反例通过。未部署或开启生产自动检索 |
| 2026-10-14 | MV2-02 首次受控生产试聊提前终止 | 2 条真实测试消息、2 次网关请求均检索超时、0 条 OB 注入；既有 Writer 因首轮测试新建 1 条 OB 记忆，次轮 Writer 失败。试聊进程已退出、原 Relay 任务恢复运行、开关确认关闭；未删改新记忆，MV2-02 不通过效果验收，等待 Sienna 审核，不启动后续阶段 |
| 2026-10-15 | MV2-02 第二次受控生产试聊完成并恢复关闭 | 4 条真实消息、2 次可靠检索分别 1.921/1.875 秒，各注入 2 条；普通闲聊/拒绝回忆均零请求，四轮 Writer 零任务，34 个记忆文件校验不变。正常 Relay/OB/心潮健康，开关关闭；纯语义与其他 Provider 仍有缺口，待人工评价，不标记全阶段完成或长期启用 |
| 2026-10-15 | MV2-02 日常启用最小收口与隔离测试 | Sienna 评价效果“还可以”；复用总开关区分日常/试聊并暴露健康状态，日常 Writer 保持正常，共用已有自然聊天提示词入口，181/181 回归通过。未重启或开启生产，未调用真实模型，等待最终启用确认 |
| 2026-10-15 | MV2-02 正式启用生产日常自动回忆 | `d0c416f` 通过原计划任务加载，维护窗口 7.211 秒；认证健康为 `enabled=true, mode=daily`、试聊关闭。首页/历史/SSE/Writer 读链路及三个服务健康，SQLite 与 Writer 计数不变；未发送测试消息或改记忆，MV2-02 完成并进入日常使用 |
| 2026-10-15 | MV2-03 日记关联代码与隔离验收 | 核对 OB 3.6.14 原生双向 relation 事务；拒绝相似度+时间自动判 `same_event/continuation_of`，仅对活动日记候选建立保守 `related_to`。OB 15/15、安装器 4/4、小家 181/181 通过；隔离安装/回退/重装哈希正确。生产未部署、未写真实关系，待 Sienna 授权受控窗口 |
| 2026-10-16 | MV2-03 正式部署在预检阶段停止 | 生产 OB 确认启用后台 embedding outbox，`create()` 入队即返回，当前关系步骤立即读新向量会竞速且无自然补建；因此未停服、未安装或修改数据。三个服务健康、MV2-02 保持 `daily`、SQLite/队列正常、恢复集 58/58 通过；状态退回待最小时序修正与隔离回归 |
| 2026-10-16 | MV2-03 向量时序阻断修复与隔离验收 | 仅在新建日记有关系候选时等待既有 outbox，4 秒内以实际向量可读为唯一成功条件，失败/超时保留日记，精确重放可幂等补链；真实 outbox 14/14、V1 8/8、可靠检索 8/8、安装器 4/4 与 6/6、小家 181/181 通过。生产未部署或写入，状态为待受控生产验收 |
| 2026-10-16 | MV2-03 一次受控生产部署与只读验收 | `f0a3028` 的 OB 单文件 overlay 及 Relay 候选透传已上线；维护上界约 107.25 秒，三服务健康、MV2-02 保持 `daily`，现有 34 bucket/10 日记/13 来源文件及 SQLite/Writer 基线逐项一致。未写生产测试日记或关系；MV2-03 状态为已部署、待真实关联验收 |
| 2026-10-16 | MV2-04 合成回放与验收收口 | 复用现有观测、严格合同及四 Provider 参数测试，新增 12 类合成 A～D 回放与 Git 忽略的人工 E 记录；小家 182/182 通过。未发真实查询、未启用试聊或改生产；纯语义实际召回、自然度与 OB 独立贡献待 Sienna 真实聊天验收，MV2-04 不标记完成 |
| 2026-10-16 | MV2-04 首次受控真实试聊与恢复 daily | Sienna 本人发送 5 条固定消息，3 次可靠检索、5 次 Codex 回复；目标记忆有命中，拒绝回忆/无关聊天零检索，Writer 零任务、OB 文件哈希不变。相似事件最终 top 2 均为同一事件；独立事件未返回的具体层次待查。纯语义与 OB 独立贡献未证实；Sienna 认为部分回复准确自然但略偏抒情。原 Relay 任务与 `daily` 已恢复，MV2-04 仅部分通过、未标记完成 |
| 2026-10-16 | MV2-04 第 2 条召回多样性只读排查 | OB 日志仅证实该查询召回/准入/返回 11/11/2，既有观测未保留 11 条候选身份；无法区分上游召回不足与最终截断，也无可通用的同事件 ID/关系。按停止条件不猜测性改排序、不重发生产查询；路线图纠正先前“被挤出”的过度断言，待另行批准脱敏候选取证后再定最小修复 |
| 2026-10-16 | 记忆链路整合优化：隔离代码阶段 | 核对实际 OB `_app` 3.6.14、心潮 3.3.9 与 MV2-03 日记 overlay；复用 OB 原生搜索/证据/关系，扩大候选覆盖、仅按活动双向非自动 `same_event` 关系保守分散、Relay 在原正文预算内最多交付 4 条并并行预取上下文；脱敏候选与阶段耗时可观测，旧 OB overlay 可单文件恢复。OB 13/13、relation 14/14、V1 8/8、安装器 7/7、心潮全量 117/117、小家 186/186 通过。尚未部署生产或再发私人查询，MV2-04 仍待真实补验收 |
| 2026-10-17 | 记忆链路优化提交收口 | OB 召回优化 `77b7f7f`、旧 overlay 精确回退 `a6a9508`、Relay 上下文并行与预算 `e285b42` 分开提交；再次验证小家 186/186、安装器 7/7。只在隔离环境验证，生产未部署；`same_event` 的非自动标记不等于 Sienna 已核实史实，真实多事件与自然度仍待授权验收 |
| 2026-10-17 | MV2-05 自主记忆连续窗口隔离实现 | 已完成自主任务取消后证据承接、已审与明确拒记窗口边界，保留 25 秒/Policy/fingerprint 与 Writer V1 写入合同；小家 188/188。真实自主保留质量待生产自然使用验收，未部署或写入生产 |
| 2026-10-17 | MV2-06 四文档审核提案隔离实现 | 本地生成逐字 SQLite 来源、目标版本哈希和完整差异的待审核稿；不自动覆盖核心文档，不把提案或私人正文提交 Git。合成验收和全量回归结果见上节；真实提案仍待 Sienna 审核 |
| 2026-10-17 | MV2-05～07 改为 OB 原生生命周期并完成隔离接入 | 小家自主路径仅调度 canonical 原文，OB `grow` 原生提炼/整合；保留显式 V1 日记。核对心潮已有 `dream` 调度、`feel` 仅只读未代理；修补 OB `I` 链元数据假成功，增加两阶段 Sienna 审核和心潮网关 `I` 写入守卫。OB 合计 42/42、原生安装器 2/2、网关守卫 2/2、小家 201/201；生产未改。当前脱水服务为 DeepSeek，原文出站未授权，原生自主开关默认关闭；MV2-04～07 真实效果均待后续验收 |
| 2026-10-17 | MV2-04～07 一次集中生产部署并启用 OB 原生自主记忆 | `a7eeaba` 完成模型厂商解耦后，以约 128.4 秒维护窗口安装检索、原生生命周期与心潮 I 守卫，Relay 健康为 `daily` 且 `native_memory=ob_grow`。三服务、网关工具、SSE/历史/Writer 只读链路通过；OB 61 个数据文件与心潮状态卷指纹前后一致，SQLite 完整且核心计数不变。未制造新记忆、提案或人格晋升；MV2-04～07 保持待真实/人工验收，`feel` 未接通 |
| 2026-10-17 | MV2-07 自主候选与单一正式晋升确认完成隔离实现 | `710ac9b` 复用 OB 原生 `I` 候选和心潮 `dream`，取消普通候选的 Sienna 前置批准；Writer 只从有双方证据的 Lucien 自我认识提出候选，禁止自主 `supersedes`，聊天侧通用 I 写权限不开放。三日见证仅生成设置页晋升提案，同意/暂缓/拒绝可追溯，只有精确确认执行 promote；`66292d1` 增加不进入聊天记录的轻量成熟提醒。小家 206/206、OB 42/42、安装/回退 6/6、心潮 117/117；生产未部署、未创建真实候选或人格条目 |
| 2026-10-17 | HIST-B 第二批九场完整会话本地整理 | 9/9 场沿 current path 完整处理，共 662 条有效消息、6 个分支点，形成 40 条候选、210 处逐字引语本地回查通过；原始导出哈希不变，既有已验收十条未覆盖。私人正文仅存 Git 忽略目录；未调用外部模型/API、未写生产 OB 或启动 HIST-C。HIST-B 暂停等待 Sienna 统一审核，剩余 59 场未自动开始 |
| 2026-10-17 | HIST-B 第二批统一改为 Lucien 第一人称 | Sienna 授权历史对话 assistant 默认归属 Lucien，仅对明确第三方、外部转贴、独立角色或真实来源冲突保留例外；不再逐场审批身份。9 场 40 条故事另存第一人称修订稿及前后对照，210 处原引语和正文引号短语重新回查，候选边界与所有来源字段不变；原版完整保留。后续 59 场默认直接采用新规则；未启动 HIST-C、写生产 OB 或继续整理 |
| 2026-10-18 | HIST-B 最终 59 场候选整理与全量核验 | 59 / 59 场完整处理，形成 110 条候选、356 条逐字引语；19 场完整审查后为零候选，0 场跳过或失败。69 场累计 160 条故事／候选；原始导出哈希不变，私人审核材料仅存 Git 忽略目录。未调用新增第三方模型/API，未改生产数据或进入 HIST-C；状态停在 Sienna 全量人工审核门 |
| 2026-10-18 | HIST-C 预检、恢复集、隔离及正式分批导入 | 160 条对账为 138 条成功新导入、21 条隐私/事实边界暂缓、1 条来源传输异常；0 条已有精确重复。断网真实 OB payload 139/139 创建与精确重放通过；生产 138 个 bucket 正文/SourceStore 逐项验收，原有 55 个文件 SHA 不变，179 个总 bucket/embedding、outbox 0。18 次标题召回 17 命中、1 漏召回。发现并修复 53 位 ID 与 ASCII JSON 传输边界；未重启 Relay、未改人格/核心文档/旧记忆，异常 bucket 未删改或重试。 |
| 2026-10-18 | HIST-C 最终全量收尾 | Sienna 批准原 21 条暂缓候选后，160 条最终为 159 条创建、1 条原位来源修复、0 暂缓/失败；生产 200 bucket / 200 embedding、outbox 0，160 条正文与 SourceStore 全验收，收尾召回 8/8。当前恢复集 22 文件、12,260,453 字节，官方导出与停服卷 333/333 一致；原有文件除授权异常 bucket 两处 source ref 外 0 变化，旧损坏 source 留作审计。Relay 已加载 ASCII 传输修复并保持 daily；未改人格、核心文档或 Writer Policy。 |
| 2026-10-18 | Memory V2 正式收口 | MV2-00～07 按当前生产范围阶段完成，HIST-C 160/160 已处理；已知 `HB-F59-C42-M05` 标题查询漏命中转日常观察，不阻断收口。不扩展功能、不重构架构、不启动 V3；提交基线缓存为 v39，未合并的阅读功能 v40 改动原样保留。 |

---

**维护规则**：这是一份长期更新的任务表，不是「一次性让 Codex 完成全部」的施工指令。新增需求先对照本文件判断是否属于当前目标；修改顺序需说明原因并获得 Sienna 同意。
