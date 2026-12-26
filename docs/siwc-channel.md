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

仅使用服务端 `visibility=list` 且 `supported_in_api=true` 的模型，保留服务器顺序，
推理级别和视觉支持来自目录。无硬编码模型、Instant 或隐藏模型入口。目录缓存
只用于已授权模型配置，可手动刷新，不保证每项都已实际推理验证。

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
授权失效、本地退出、动态目录过滤、SSE 完成/断流、原生工具真实写入与续调、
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
