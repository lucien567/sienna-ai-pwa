# ChatGPT 订阅授权渠道（SIWC）

SIWC 是独立的本地个人项目渠道，直接调用公开 Responses API，不使用 Codex
Harness、Thread 或已有 Codex 登录凭证。官方可行性实验已成功，不需要重复基础测试。

首次安装在 Debian 运行 `sh scripts/install-siwc.sh`。支持 Node.js >=22.12，
Android 默认可直接调用原生 Termux Node，非标准路径使用 `SIWC_NODE_BIN`。
正式更新及预览的依赖安装也会执行此脚本，不在服务启动或聊天中联网安装。

设置 → 对话模型 → ChatGPT 订阅 · SIWC，点击 Continue with ChatGPT，然后打开
返回的授权链接，始终在同一个手机浏览器中完成流程。在手机浏览器允许 ChatGPT plan usage 后返回小家，页面刷新授权
状态和模型目录。选择模型，再明确点击切换对话。其他任务从原有统一模型选择器
选择 SIWC；添加授权不会修改任何任务或现有聊天渠道。

凭证位于 `SIENNA_DATA_DIR/siwc/`，不进入 provider-settings.json 或 Git。
目录 0700、文件 0600，原子替换，进程锁保护刷新令牌轮换，刷新中断保留待验证
检查点。到期自动刷新，明确无效后显示重新授权。退出会清除本地凭证并尝试
远端撤销，失败明确报告；可在 ChatGPT 设置断开该应用。

保留服务端返回的完整模型目录及每项的 `visibility`、`supported_in_api`，不再按
显隐或 API 声明过滤。管理页面和聊天选择器分别分组标注服务端隐藏项，并保留
声明不支持 API 或未声明支持的项供用户自主选择。目录声明不是调用权限；实际
限制及失败由服务端返回。推理级别和视觉支持来自同一目录，无硬编码模型或档位。
目录缓存可手动刷新，不保证每项都已实际推理验证。

复用 ModelInput、固定工具顺序、Skills、权限检查、工具执行与续调、摘要、召回、
背景任务预算、调用记录及熔断。Responses 适配固定使用 store=false、stream=true，
工具按 namespace 提交，续调携带本次返回的输出（含加密 reasoning）与工具真实
回执，不使用 previous_response_id 或云端会话存储。每次 HTTP 请求独立记录实际
Token、缓存与推理数据，无自动重试，不推算订阅额度百分比或 API 费用。

官方参考：

- https://developers.openai.com/cookbook/articles/sign-in-with-chatgpt
- https://developers.openai.com/siwc/token-sharing-open-source/sign-in
- https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference
- https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations

上游 OAuth 实现和许可见 `server/siwc/vendor/README.md`。

## 本次验证与待试用

使用官方实验结果作为基础成功基准，本阶段没有复用实验凭证，也没有再次发起
真实订阅推理。新增离线测试覆盖 OAuth 成功与 nonce 拒绝、权限返回、刷新轮换、
授权失效、本地退出、完整动态目录及服务端状态、SSE 完成/断流、原生工具真实写入与续调、
Token/缓存落库、鉴权接口和统一任务选项。测试使用临时数据库及合成凭证。

待试用项为小家内的手机浏览器授权、实际订阅工具续调与视觉输入、长运行自动
刷新、PWA 控件手感，以及 ChatGPT 用量页中的账单归属。离线测试与目录声明
不等于所有模型和上述场景已经真实服务验证。无数据库迁移，无自动渠道切换。

## Android 授权网络故障修复

PR #160 首次试用时，服务 PATH 优先选中 Debian `/usr/bin/node`。在同一个
FastAPI 服务环境中独立请求官方 OIDC discovery，Debian Node 返回
`UND_ERR_CONNECT_TIMEOUT`；Termux 原生 Node 返回 HTTP 200 且 issuer 正确。
两边均未配置 HTTP_PROXY/HTTPS_PROXY/ALL_PROXY，没有证据表明问题来自代理。
Debian DNS 配置与 Android 系统解析不同，但此检查未进一步认定底层网络根因。

SIWC 现在优先使用已验证的 Termux 原生 Node，仍以 SIWC_NODE_BIN 显式配置
为最高优先级，其他环境回退到 PATH。官方 OAuth 实现、权限、凭证目录和
模型请求协议保持原样。不更改 Debian 全局网络或其他渠道。

## Android 本地回调与授权会话

回调复用独立实验成功的 `http://127.0.0.1:18956/auth/callback`，由原生 Node
只监听 IPv4 回环；端口被占用时明确报告 `callback_port_unavailable`，不改用随机
端口或公网入口。授权请求及令牌交换使用完全相同的 redirect URI。官方回调的
Host、state、PKCE、nonce、OIDC 校验保持原样。

回调页由独立监听器提供，不跳转到 PWA。授权完成后可关闭该页；监听器结束后
不要刷新或重新打开回调网址。小家通过已有状态接口轮询，重新打开设置时也会
继续检查正在进行的授权。再次点击登录会结束旧监听并创建新的 state、nonce 和
PKCE 会话，旧链接不再使用。出现 `login_challenge_not_found_in_session` 时请重新
开始并打开新链接，不在浏览器间转移旧流程。

排查时发现小家已保存一次 `connected` 连接；未清除该连接，也未将浏览器错误
直接认定为令牌交换失败。已离线验证固定回调、错误 Host/state 拒绝且不消耗会话、
nonce 拒绝、端口占用失败和重新登录替换旧会话。随机端口是否直接导致本次浏览器
不可达，以及官方会话错误的具体触发原因，尚未实机确认；修复后仍需手机验收。

## 推理等待与断管错误修复

`4bf091a` 的 GPT-6-Sol 失败调用记录为 `BrokenPipeError`，耗时约 92 秒、
无上游用量。现场存在持续等待浏览器的登录进程，目录与推理子进程排队等待
同一凭证锁。桥接层等锁失败后提前退出，Python 向较大的聊天输入管道写入时
断管，遮住了 `ELOCKED` 并被通用连接错误提示误报为网络/证书问题。

登录的浏览器等待阶段现在释放共享凭证锁，登记和连接写入仍加锁并原子保存；
刷新令牌轮换保护保持原样。Python 遇到断管仍读取桥接层的结构化错误；桥接层
保留 HTTP 状态和底层连接错误码，日志只记录操作、错误码、状态和类型，
不记录凭证、请求内容或响应正文。未改授权协议、目录协议或推理输入/工具/缓存。

授权、目录和推理均由同一个 SIWCClient 选择 Termux 原生 Node；推理使用与
独立实验相同的官方 OpenAI Node SDK、Responses 地址、内置 fetch 和禁止自动
重试配置。无计费 HEAD 检查中，服务环境及独立 Termux 环境均收到 HTTP 401，
没有证据说明当前推理切回了 Debian Node。

离线回归覆盖等待浏览器时已有连接继续推理、提前拒绝大输入时保留锁错误，
以及 SDK 底层连接错误码。真实验证使用手机服务环境、小家 LocalExecutor、
现有原生工具目录和隔离数据库，`gpt-6-sol` 返回 HTTP 200 及
“SIWC 聊天验证成功。”；调用记录 succeeded，输入 3779、输出 12 tokens，
自动重试 0 次。此前第一次真实验证返回笼统的 `siwc_unavailable`，旧诊断未保留
其底层原因，不能据此判定网络故障；后续带诊断的独立验证成功，未重放用户聊天。

## 流超时分类与聊天等待上限

后续 `gpt-5.6-luna` 有一次 22 秒、44078 输入 tokens 的聊天成功记录，另一次
约 121 秒后报 `stream_interrupted`，当时连接仍为 connected。小家把通用的
120 秒时限传给 SIWC；SDK 的 SSE 迭代会吞掉部分中止异常，随后桥接层因缺少
`response.completed` 而误报断流。离线测试已复现这条误分类路径；旧日志没有
完整事件统计，不能据此排除当次还有上游因素。

普通 SIWC 聊天现在采用 OpenAI Node SDK 默认的 10 分钟上限，后台任务沿用
原预算。桥接层显式区分本地截止 `inference_timeout` 与未完成的上游断流
`stream_interrupted`，两者提示均不再要求重新授权。仍必须收到完成事件才可
视为成功，不把部分文字当作完整回复，也不自动重试。模型输入、工具和缓存
布局保持原样。针对性离线检查覆盖超时、正常完成、真正截断流及前后台预算；
未重放此次失败的私人聊天，长回复效果仍待手机验收。

## 完整目录、聊天推理档位及缓存排查

模型管理与聊天模型选择器使用同一份完整目录。服务端隐藏项单独分组并标注，
`supported_in_api=false` 或未声明支持的项也保留并标注，不以此作为客户端调用
权限门槛。当前实际目录取得 13 项，其中 4 项为隐藏状态；未逐个调用验证。
后续新增模型按返回数据展示，不维护固定名单。原生选择面板复用 optgroup，
聊天模型面板复用现有分组及搜索组件，授权检查保持不变。

聊天选择器现在从当前 SIWC profile 获取动态推理档位、默认值及个人选择，
复用现有强度按钮和 `/settings/siwc/reasoning` 保存接口；管理页与聊天入口共用
按模型保存的数据，下一次请求通过既有 `reasoning.effort` 参数发送。不增加硬编码
档位、不改其他渠道或模型输入布局。离线测试覆盖未来动态档位、隐藏/声明不支持
API 的模型仍可选、参数到达请求、服务端拒绝真实上报，以及非零缓存数的落库。

上一阶段缓存排查结果（稳定会话头修复前）：

- 最近连续两次 `gpt-6.2-astra` 的原始响应 `input_tokens_details.cached_tokens`
  与 `cache_write_tokens` 都为 0，SQLite 的对应字段也为 0，没有发现解析或统计遗漏。
  非零的合成 Responses 用量经过执行、归一化和 SQLite 记录后仍保留真实数值。
- 对应两轮人格指令、工具定义及顺序、核心记忆和摘要指纹均相同；动态背景位于
  后部。保留现有输入分层与工具顺序，不为缓存重排或删改上下文。
- 正式请求没有设置缓存参数。官方说明自动缓存默认开启，但 SIWC 不支持旧的
  `prompt_cache_retention`；文档中的 `prompt_cache_options` 不能直接假定适用于
  当前授权路由。使用当前模型及合成稳定长前缀进行专门对照时，服务端对
  `{mode:"implicit"}` 返回 HTTP 400、`invalid_parameter`、
  `param=prompt_cache_options`、`prompt_cache_options is not supported on this model`。
  两次请求均在参数校验阶段被拒，完成的模型轮次为 0；第二次只补取明确的错误详情，
  未继续第三次试错，也未重放私人聊天。
- 因此保留原本的自动缓存请求方式，不加入已被拒绝的字段，不虚构命中、不推算
  隐藏用量。可以确认真实响应的读写计数为零，不能仅凭“不支持此参数”断言模型
  完全不支持缓存，也无法从本地日志确定服务端没有自动写入的具体原因。
  本次未确认缓存命中得到修复，后续以实际响应计数为准。

参考：[Prompt caching](https://developers.openai.com/api/docs/guides/prompt-caching)、
[SIWC preview limitations](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations)。

## SDK 请求核对与会话亲和性修复（2026-12-27）

在 OpenAI JS SDK 7.21.0 的 fetch 边界截获离线合成请求，确认最终序列化请求体
就是 `JSON.stringify(responseBody(body))`。同一输入跨两个新 SDK 实例的请求体及
请求头完全相同；内部超时字段没有进入请求体。初始 developer 消息、完整工具定义
及其顺序在工具续调中保持一致，原始输出和 encrypted reasoning 只追加到历史末尾。
转换器没有加入时间戳、随机消息 ID 或逐轮变化的缓存字段；未改公共 ModelInput、
记忆注入、稳定前缀或缓存断点布局。

对照本机 Codex 0.178.0 对应版本的
[请求构造源码](https://github.com/openai/codex/blob/rust-v0.178.0/codex-rs/core/src/client.rs)：
Codex 有按会话派生的 `prompt_cache_key`，同时发送稳定的 `session_id` 请求头，
源码特别说明 ChatGPT 的缓存亲和性来自该请求头。小家 Codex 渠道保留本地 thread，
通过 RPC 提交历史增量；这不等于云端永久存储。其内部 WebSocket 路径可复用同连接
的响应，HTTP 路径仍提交所需 input。SIWC 采用 HTTP/SSE，原先既没有这个请求头，
也没有缓存键；按订阅路由要求不发送 `previous_response_id`，工具续调提交完整历史。
没有复制 Codex 的专用 endpoint、身份、遥测、工具或线程实现。

使用同一账号、`gpt-6.2-astra`、目录声明支持的 `low` 档位，顺序完成四次合成请求。
请求正文逐字节相同：18,007 字节，SHA-256 为
`6ae91482182350053d6dfdedfacee2b0116eb369eb860ef27179b8460298565e`。
内容为 160 条公开阅读室合成记录，仅要求回答 OK；没有私人聊天、工具或图片。
只在第 3、4 次加入同一个新生成的 `session_id` 请求头；没有加入缓存键或其他缓存
参数，没有重试，也没有再次发送已被拒绝的 `prompt_cache_options`。

| 请求 | 稳定 session_id 头 | 输入 token | cached_tokens | cache_write_tokens | 输出 token |
| --- | --- | ---: | ---: | ---: | ---: |
| 1 | 无 | 4192 | 0 | 0 | 5 |
| 2 | 无 | 4192 | 0 | 0 | 5 |
| 3 | 有 | 4192 | 0 | 0 | 5 |
| 4 | 同第 3 次 | 4192 | 4189 | 0 | 5 |

四次均收到 HTTP 200 和 `response.completed`。实验准备时另有一次使用未受支持的
`reasoning.effort=none`，在参数校验阶段返回 HTTP 400/unsupported_value，未收到
完成响应；随后读取本地目录选择受支持档位，才执行上述四次对照。原始合成 usage
和提交状态保留在手机私有临时证据文件，不提交凭证或正式数据。

对照支持补齐客户端会话亲和性的最小修复：按本地 SIWC 目录、调用来源和会话标识
派生不含原始标识的稳定 UUID，仅经内部桥接字段送为 `session_id` 请求头。同一聊天
跨轮、同轮工具续调复用，窗口及调用来源分离；无会话的调用退回本次任务范围，
预览与正式目录分离。此值不进入模型 input 或工具定义，不新增持久化状态。
不额外增加 `prompt_cache_key`，也不增加尚未验证支持的参数。

这组小样本确认了当前订阅授权路由能够返回非零缓存命中，且会话头对照后的第二次
确实命中；不能证明所有旧的零命中都由缺失会话头导致，也不能保证今后每轮命中。
尤其第 3 次写计数仍为 0、第 4 次却命中，不应把写计数为零解释为服务端绝无缓存。
已达到修复所需证据，停止进一步推理试错。

`usage` 是实际 token 计数，不是订阅扣额账单。本次没有可用于逐请求核对的订阅扣额
明细，不能将普通 API 缓存读写价格或折扣乘到订阅额度上，也不承诺按命中比例节省
订阅额度。实际限额及用量以
[ChatGPT 用量设置](https://chatgpt.com/settings/usage)为准，见
[SIWC 用量说明](https://developers.openai.com/siwc/ui-ux-guidelines)。


## 针对性接入审计后的修复（2026-12-27）

凭证锁现在仅覆盖连接读取、刷新令牌轮换与必要写入，目录 HTTP 请求及推理 SSE
均在释放锁后执行。同一授权目录的并发刷新仍串行读取最新连接，只轮换一次。
普通目录或推理请求的 401 保留可恢复凭证并报告真实错误，不自动刷新重放；仅明确
不可恢复的刷新授权或刷新身份校验失败将连接标记为需要重新授权。临时刷新失败与
待验证轮换检查点继续保留。

应用通过异步子进程调用桥接层。取消及已有外层截止时间会终止本地传输，先请求
正常退出，必要时在既有 5 秒清理期限后强制回收。关闭期间只接收已返回的用量，
不继续发布正文，不执行后续工具调用，也不自动重发。实际收到的用量在调用记录
结束前保存；未返回的计数保留未知，不估算为零。SIWC 的 inference_timeout 统一
计为 timeout，工具日志使用 siwc 渠道标识。普通聊天与后台原有推理预算不变。

复用回复诊断记录首原始正文与首可见正文延迟；每次请求的 siwc_transport 保存
进程启动、等锁、凭证准备、提交、响应头、首 SSE、首原始正文、模型完成和传输
结束计时。桥接阶段使用桥接进程内的相对毫秒，不能与 Python 时间原点直接相减。
记录仅含阶段、请求序号与耗时，不保存凭证、session_id、输入或响应正文。

离线回归覆盖 SSE 期间释放锁、并发刷新一次、目录和推理 401 保留凭证、刷新
失效、取消回收与强制回收、外层截止、关闭期间用量、大于 64 KiB 的用量事件、
诊断落库及渠道归属。没有额外发送真实或付费模型请求。session_id、模型输入、
工具及 Skills 续调、缓存和记忆机制保持原样；修复后的真实等待与缓存表现由正常
试用记录继续观察，不据离线测试承诺服务端延迟或订阅额度变化。
