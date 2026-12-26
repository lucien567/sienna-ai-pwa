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

缓存排查结果：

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
