# 审计修复阶段 B｜已确认设计约束

状态：2026-10-11 已完成代码施工；自动化与本地浏览器验收通过，真实通道联调结果见下文。

## Codex 执行超时

- 单轮总执行时限默认 600 秒，连续无有效进展时限默认 300 秒；两个参数集中配置。
- 普通连接心跳和无内容的 `Reconnecting` 不算有效进展；应结合 App Server 的真实事件判断，避免打断正常长时间思考。
- 超时后安全终止当前执行、释放 busy 状态并保存可手动重试的失败记录。
- 保留用户原始消息，不自动重复提交模型请求，避免重复回复或重复记忆写入；界面明确提示超时并允许手动重试。

## 多 Provider 真实图片输入

- 不采用“对非 Codex Provider 禁用附件”作为最终方案。Codex、Claude Code CLI、Anthropic-compatible、OpenAI-compatible 在实际模型支持视觉时，都必须把真实图片交给模型；文件名或本地路径文字不能冒充图片输入。
- 保留现有前端上传、预览、SQLite 关联、附件存储、大小与数量限制及 Codex 图片链路，不重新设计附件系统，不公开私人图片，不把图片内容或敏感路径写入普通日志。
- Claude Code CLI 需先核实当前版本的真实图片输入方式及禁用 Read 工具的影响，不得通过开放不受限本地读取权限绕过；Anthropic-compatible 使用 Messages API 多模态内容块；OpenAI-compatible 按实际 Chat Completions 兼容能力发送，并提供必要的视觉能力配置。
- 支持文字加图片、多张图片、带图片消息手动重试，以及会话内切换 Provider 后的图片上下文；已有图片路径不得作为文本上下文发送。
- 不支持视觉的实际模型须在发送前明确提示；后端不支持或请求失败时准确报错，不让模型猜图。
- 自动化测试覆盖各 Provider 请求格式、单图/多图、图文混合、重试、Provider 切换和不支持视觉的错误。真实联调使用无隐私测试图，并要求模型识别指定内容；模拟成功不能代替四条通道各自的真实视觉验收。

阶段 B 不改变单一 Lucien 身份、记忆写入政策、记忆算法或 Provider 路由策略，也不扩展图片生成、视频、音频或强制新增付费 API。

## 实施与验收记录

- Codex 单轮总时限与无有效进展时限分别集中为 600 秒和 300 秒；超时会中断当前 turn、保留原消息与失败回复槽，释放 busy 状态并允许手动重试。空 `Reconnecting`、心跳与重复 token usage 不刷新进展时钟。
- Codex 延续本地图片参数；Claude Code CLI 使用 `stream-json` 的 base64 图片内容块并继续禁用 `Read`；Anthropic-compatible 使用 Messages API 图片块；OpenAI-compatible 使用 Chat Completions `image_url` data URL。图片数据和本地路径均不写入普通日志。
- compatible 配置新增“当前模型支持图片输入”显式开关；未确认时在上传和消息写入前阻止发送。已通过真实识图的 OpenAI-compatible 当前模型已启用，返回 503 的 Anthropic-compatible 当前模型保持关闭。历史图片按原用户消息附回上下文，当前消息优先，总计仍受 4 张图片限制。
- 无隐私测试图真实联调：Codex 通过；OpenAI-compatible 通过；Anthropic-compatible 当前配置模型返回 HTTP 503，但同一服务的备用视觉模型通过；Claude Code CLI 因本机未安装可执行文件，未完成真实联调。后两项不得记作完整通道验收通过。
- 本地浏览器冒烟通过：视觉能力未确认时显示明确提示，测试图未上传、消息未写入。自动化覆盖超时、单图/多图、图文混合、手动重试、Provider 切换后的图片上下文，以及三种非 Codex 请求格式。
