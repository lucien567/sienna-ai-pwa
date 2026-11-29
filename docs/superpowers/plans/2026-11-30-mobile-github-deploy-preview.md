# 手机端 GitHub、版本管理与开发预览实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 复用 Termux GitHub 登录，修复 Codex/Pi 开发权限，并为手机 PWA 增加独立运行的版本部署、回退和完整开发版预览。

**Architecture:** 一个受本机令牌保护的独立管理进程执行 Git/安装/服务重启和预览生命周期；FastAPI 代理并校验请求。Termux GH_CONFIG_DIR 仅在受控子进程环境中使用。正式数据独立于代码 checkout，预览使用独立持久测试目录及动态分配 loopback 端口。

**Tech Stack:** Python 3.13 / FastAPI / asyncio subprocess / SQLite backup / shell / 原生 PWA JavaScript。

**Spec:** `docs/superpowers/specs/2026-11-30-mobile-github-deploy-preview-design.md`

## Global Constraints

- 只监听手机 loopback；管理及预览进程不得暴露到局域网或公网。
- GitHub 凭据不进网页、数据库、日志或 Git；复用 Termux 的 `GH_CONFIG_DIR`，仅在 Git 子进程使用 `!gh auth git-credential`。
- Codex 写权限限于当前项目；Pi 文件权限限于当前项目；shell 命令逐条审批。
- 分支/PR 部署、直接部署、回退均由用户确认；不合并 PR。
- 正式聊天数据库、记忆、Provider 配置、图片与附件位于正式数据目录并不得被代码部署覆盖。
- 开发预览使用隔离数据库、Provider 配置、上传目录和独立端口；可停止并闲置释放进程。
- 基于当前手机开发分支，创建任务分支与独立 PR，不合并。

## Review Focus

- 管理进程重启/崩溃不会把“运行中”任务误报成功，并可恢复失败中的服务。
- 恶意分支名、PR 编号、工作区路径或私密文件不能越界部署、提交或泄漏凭据。
- 预览启动失败、闲置停止、端口冲突与正式实例重启均保持两个数据目录隔离。
- 依赖安装/应用启动失败时，代码回退与正式数据库恢复流程有明确记录。
- 手机 PWA 在主服务短暂停止时能留在工作间并恢复读取部署状态。

---

### Task 1: Termux GitHub 授权桥接与 Codex/Pi 工作区权限

**Files:**
- Modify: `scripts/start-reading-mobile.sh`
- Modify: `server/workroom_git.py`
- Modify: `server/workroom_tools.py`
- Modify: `server/workroom_agents.py`
- Test: `server/test_workroom.py`, `server/test_workroom_git.py` (create if absent)
- Modify: `docs/reading-mcp-android.md`

**Interfaces:**
- `GH_CONFIG_DIR` is the Termux `~/.config/gh` directory, exported only when it exists; status exposes only authorized/unavailable, never path/token.
- Authorized Git push invokes GitHub CLI's credential helper for that subprocess; all existing repository and private-path checks remain in force.
- Codex thread sandbox is `workspace-write` with only `project` writable and network disabled; dynamic tools are registered only where the installed App Server schema supports them, and restored-thread availability is verified by RPC. Shell remains disabled natively and uses the exact-command approval tool.
- Pi's temporary environment inherits `GH_CONFIG_DIR`; its file paths and shell approval guard remain unchanged.

- [ ] Add failing tests for GH configuration wiring, Git credential helper invocation, Codex workspace-write sandbox params, dynamic tool protocol placement, and approval boundary.
- [ ] Run those tests and confirm failures describe missing behavior.
- [ ] Implement the minimal env and App Server parameter changes.
- [ ] Run `python -m unittest server.test_workroom server.test_workroom_git server.test_codex_chat` in Debian venv; check secret-free error paths.
- [ ] Commit this task.

### Task 2: Independent manager process and durable version deployment

**Files:**
- Create: `server/mobile_manager.py`
- Create: `scripts/start-mobile-manager.sh`
- Modify: `scripts/start-reading-mobile.sh`, `scripts/stop-reading-mobile.sh`
- Modify: `server/main.py`
- Test: `server/test_mobile_manager.py` (create)

**Interfaces:**
- Manager binds only `127.0.0.1:18789`, authenticates via a mode-0600 token outside checkout, and stores state/history under `${SIENNA_MOBILE_HOME}/run`.
- FastAPI routes proxy status, target list, deploy, rollback, and preview calls; asynchronous accepted jobs expose stable IDs and progress stages.
- Deploy targets are validated branch names, positive PR numbers fetched from `refs/pull/<n>/head`, or local workroom session snapshots. Local snapshots use a temporary Git index and do not modify the source repository index or working tree.
- Each code switch first creates a separate 0600 SQLite online backup file in the private data area, retaining the latest 10 backups created by this feature. It refuses dirty application checkouts, installs dependencies and checks health. Any failure restores the previous commit and restarts services.
- Manager restart reconciles incomplete jobs as recovery-required; it never infers success from a stale running marker.
- Emergency shell start/stop remains independent of manager and FastAPI.

- [ ] Write failing manager tests for target validation, token auth, persistent progress/history, separate 0600 database backups and 10-file retention, rollback, dirty checkout refusal, health-check failure recovery and stale-task reconciliation.
- [ ] Implement the local manager server and durable state without placing credentials in logs.
- [ ] Add FastAPI proxy endpoints with repository-root and session checks.
- [ ] Add service startup/stop integration; prove manager stays alive when FastAPI service restarts.
- [ ] Run manager and workroom backend tests in Debian venv.
- [ ] Commit this task.

### Task 3: Isolated full application preview lifecycle

**Files:**
- Modify: `server/mobile_manager.py`, `server/main.py`
- Modify: `server/workroom.py`, `server/workroom_git.py`
- Test: `server/test_mobile_manager.py`, `server/test_workroom.py`

**Interfaces:**
- Preview binds an available loopback port distinct from 18788; candidate code runs with a private 0700 preview data root, separate empty SQLite DB, provider settings, uploads, session secret, and no inherited production secrets.
- Start is on demand; explicit stop and idle expiry terminate only the preview process group. Preview test data is kept separate from production and is not committed.
- Local workroom snapshot and remote branch/PR source share the same preview launcher; response carries a loopback URL and preview lease ID.

- [ ] Add failing tests for preview environment allowlist, unique loopback port, fail-closed path separation from production/checkout, independent data paths, stop and idle-expiry behavior.
- [ ] Implement manager-owned preview launch, monitor, stop and status.
- [ ] Exercise preview APIs against a temporary project and prove formal paths are absent from child environment.
- [ ] Run the focused backend tests and commit.

### Task 4: Mobile settings version manager and full-screen workroom preview

**Files:**
- Modify: `web/index.html`, `web/app.css`, `web/src/10-navigation.js`, `web/src/30-settings.js`, `web/workroom/index.html`, `web/workroom/workroom.js`, `web/workroom/workroom.css`
- Create: `web/workroom/preview.html`, `web/workroom/preview.js`
- Modify: `scripts/build_web_app.py` output `web/app.js`, `web/sw.js`
- Test: focused Node tests under `web/` (create only as needed)

**Interfaces:**
- Settings category “版本与更新” displays running branch/commit, recent deployments, update targets and progress; deploy/rollback require an explicit confirmation.
- Workroom has “预览开发版本” and “直接部署” actions. Full-screen preview embeds its isolated port and provides return, continue editing, refresh, deploy confirmation, and manual close.
- Existing HTML preview remains unchanged; preview is optional.
- Frontend detects main-server restart, polls health, and reloads manager state after recovery without losing the current session URL.

- [ ] Add failing frontend assertions for settings entry, confirmation gates, preview navigation and existing HTML preview retention.
- [ ] Implement phone-sized controls using current settings/workroom styles.
- [ ] Rebuild `web/app.js`; update PWA cache version and verify `--check`.
- [ ] Run the minimal relevant Node tests and commit.

### Task 5: Integration verification, mobile deployment and PR

**Files:**
- Modify: docs as needed for Termux authorization, deployment, preview and emergency recovery.

- [ ] Run focused Debian unittest suites, build consistency and focused frontend tests.
- [ ] Exercise existing Termux GitHub authorization through Debian `gh` status without printing credentials.
- [ ] Use a temporary project to verify Codex and Pi file writes and exact-command approval; verify Git operations against local bare test remote, and GitHub capability status without publishing a test commit/PR.
- [ ] Start full app preview from a temporary/local project, verify separate port and data path, then stop it and verify formal service remains healthy.
- [ ] Deploy current development branch to phone after explicit user scope already granted; check PWA settings/workroom HTTP responses and formal data directory identity only (no contents).
- [ ] Commit and push task branch; open a separate PR targeting `feat/mobile-developer-workroom` (stacked on the current phone workroom PR), leave both PRs unmerged, and provide the PR link plus mobile verification results.
