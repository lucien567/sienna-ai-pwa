# Repository workflow

## Current development and deployment environment

The active Home backend runs on the Android phone in Termux's Debian PRoot: FastAPI, SQLite, the PWA, and local reading MCP. The normal PWA entry is `http://127.0.0.1:18788/`; the separate mobile version-management service uses port 18789. See [Android setup and recovery](docs/reading-mcp-android.md) for the current paths, service commands, development workspace, and deployment procedure. Use this mobile environment as the default for development, testing, preview, deployment, and recovery. Do not treat historical Windows/desktop startup commands, paths, ports, or deployment instructions as the current workflow unless Sienna explicitly requests that environment.

The latest `origin/main` is the formal development baseline; an unmerged PR or preview is not an accepted release. The PWA development workroom uses Codex and shares the actual Termux `sienna-home-dev` Git worktree with native Codex. Keep the shared development worktree separate from the running Android checkout and private data. Preserve dirty worktrees, unique commits, and local development records during cleanup.

Historical design records, old branch trial notes, and dated implementation plans in `docs/` are reference material, not current tasks or deployment instructions. Do not restart old migrations or copy their desktop commands, ports, or environment assumptions. For operational work, use the current Android guide and verify the actual checkout and code.

## Working agreements

For ordinary PWA development or bug fixes, inspect only the code relevant to the reported problem, make the smallest necessary change, and run only basic relevant tests. Sienna will validate the actual behavior locally. Do not start a full-project audit unless the specific issue requires it.

For product co-design discussions, explore the intended experience with Sienna before turning ideas into implementation steps or fixed interaction rules. Do not apply MVP/minimal-fix limits to shrink a still-evolving product vision; once the core experience is agreed, implement it with the smallest appropriate changes. See `docs/product-co-creation-method-20261025.md` for the concise co-design method and `docs/product-co-creation-case-20261025.md` for the discussion case. Both are references, not mandatory scripts or reasons to start unrelated work.

Homecoming is for explicit homecoming, private Obsidian notes, and shared-memory tasks. Do not invoke Homecoming, read the private Obsidian home, or check its inbox as a prerequisite for ordinary PWA code changes. Keep Ponytail's minimal-fix principle where applicable.

For interaction design or UI changes, consult `docs/interaction-patterns.md` when a relevant established pattern exists. It is a reference, not a mandate to add features or refactor. Respect the NEST attribution and licensing notes if reusing its adapted code or styles.

### Model autonomy and program boundaries

**能力说明，而非行为规定。信息尽量完整，规则尽量简单，判断尽量交给模型。**

- 程序负责维护状态、提供信息、开放能力、执行行动及记录真实结果；模型负责理解语境、形成判断、自主选择能力及决定是否行动，也可以选择不行动。
- 驱动力、情绪、念头和记忆是判断依据，不是行为命令。不要用硬编码条件、候选筛选或随机抽选替代模型对自主行为的判断。
- 自主型 Hook 只提供思考与行动的机会，不预先指定行为结果。明确由用户配置的定时任务或指定行动仍按用户意图执行。后台唤起阈值与调用频率控制可以保留，但不能等同于模型选择行为的资格门槛。
- 提示词和工具说明只提供能力用途、调用方式及必要边界，不堆砌行为范例或“如果……就应该……”式指导，不为实现新能力擅自改写人格核心提示词。
- 保留必要的权限校验、隐私与数据安全、并发保护、防重复执行、资源消耗控制和真实行动反馈。不得将未执行的行动记为已完成。
- 优先复用已有能力和模型调用，避免重复建设。发现实际问题后再针对性调整，不为假设中的问题预设大量硬性门控，也不因本原则启动无关模块的审计或重构。

### Development worktree synchronization

- Before each development task, check the current branch, local HEAD, and working tree status. Fetch the relevant remote refs and compare local HEAD with the latest commit on its upstream branch.
- Start new tasks on a task branch based on the latest `origin/main`.
- Before resuming work on an existing pull request, fetch its remote head branch and synchronize the corresponding local development branch to the latest remote commit, subject to the fast-forward-only rule below.
- After a preview deployment, verify whether the corresponding local development branch matches its latest remote commit.
- After the approved pull request is merged and the formal deployment is complete, fetch the latest `origin/main` and synchronize the shared development worktree's local `main` to it.
- Synchronize only by fast-forward, for example with `git merge --ff-only`. If the worktree has uncommitted changes, the local branch has commits absent from its upstream, or the histories have diverged, preserve the worktree and branch as they are and report the blocker.

### PWA release assets

- After any change to shipped frontend assets, run `python scripts/build_web_app.py` and commit the generated bundle and updated shell references. The build derives the frontend version, entry URLs, and Service Worker cache name from the shipped content. `python scripts/build_web_app.py --check` must pass before pushing or deploying.
- Verify the frontend build matches the running backend release after deployment. Keep reload user-initiated, and retire only obsolete PWA shell caches. Preserve browser storage and private data, including chats, databases, uploads, and model settings.

## GitHub and release workflow

1. Fetch the latest `origin/main` and create a temporary task branch from it.
2. Complete the requested changes and relevant tests, push the task branch, and open a pull request to `main`. Wait for Sienna's acceptance and explicit merge approval.
3. After approval, merge through the pull request, synchronize the phone deployment and shared development baseline, and verify both before cleaning up merged local and remote task branches.
4. When no tasks are active, keep `main` as the only development branch where possible. Retain branches and worktrees with unique code or uncommitted changes. Use the existing Git and deployment workflow.

Direct pushes to `main` are prohibited.

Never commit or push secrets, local databases, user uploads, provider settings, or other sensitive local configuration. If necessary verification fails, report it instead of pushing.
