# Sienna AI PWA

基于 Tidal Echo 的私人 AI PWA。第一版只验证一条最小链路：

`手机 PWA -> Windows 本地后端 -> 一个 AI -> 流式回复到手机`

## 当前阶段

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
- Tailscale Serve 已验证：`https://desktop-qlk367t.tailcd0880.ts.net/` 仅在当前 Tailnet 内可用，并转发至 `127.0.0.1:8787`。

本机启动：

```powershell
npm start
```

`npm start` 会读取本机 `.env` 中的 relay 密钥。电脑本机可打开 `http://127.0.0.1:8787`；同一 Tailnet 内的手机使用上面的 HTTPS 地址。

#### Windows 自动启动

已注册 Windows 计划任务 `Sienna AI Relay`：当前用户登录 Windows 后，以普通用户权限自动启动 relay，不使用管理员或 SYSTEM 权限。Tailscale 自身作为 Windows 服务自动启动，Serve 配置会继续转发到本地 `8787` 端口。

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

## 第一版明确不做

- 图片与附件
- 推送通知
- 语音与实时通话
- 多模型选择
- 多 AI 群聊
- shared memory 自动写入
- 第二套 Xinchao + Ombre Brain

## 约束

- 模型密钥只保存在后端。
- 公网地址、端口、路径和密钥全部配置化。
- 心潮与 Ombre Brain 不直接暴露给 PWA。
- 优先使用 Tailscale Serve；确需公网访问时再使用 Funnel。
- 第一版只预留 `conversation_id` 与 `sender_id`，不建立完整多 Agent 系统。

## 上游项目

- Tidal Echo: https://github.com/anhe2021212-spec/Tidal_Echo
- Xinchao Nian: https://github.com/tianyupaipai-cmd/xinchao-nian

