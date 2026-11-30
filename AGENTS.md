# Repository workflow

## Current baseline

The Android release accepted by Sienna includes the API model settings, local reading MCP, Codex and Pi workroom, GitHub version management, isolated preview, and deployment from PRs #86–#91, with five retained rollback backups after #92. The latest `origin/main` is the formal development baseline.

Use the same up-to-date development project for Codex and Pi, based on the latest formal release. Check its branch, commit, and local changes before each new task. Keep it separate from the running Android checkout and private data. See [Android setup and recovery](docs/reading-mcp-android.md) for the shared default project and service commands. Preserve dirty worktrees, unique commits, and local development records during cleanup.

## Working agreements

For ordinary PWA development or bug fixes, inspect only the code relevant to the reported problem, make the smallest necessary change, and run only basic relevant tests. Sienna will validate the actual behavior locally. Do not start a full-project audit unless the specific issue requires it.

For product co-design discussions, explore the intended experience with Sienna before turning ideas into implementation steps or fixed interaction rules. Do not apply MVP/minimal-fix limits to shrink a still-evolving product vision; once the core experience is agreed, implement it with the smallest appropriate changes. See `docs/product-co-creation-method-20261025.md` for the concise co-design method and `docs/product-co-creation-case-20261025.md` for the discussion case. Both are references, not mandatory scripts or reasons to start unrelated work.

Homecoming is for explicit homecoming, private Obsidian notes, and shared-memory tasks. Do not invoke Homecoming, read the private Obsidian home, or check its inbox as a prerequisite for ordinary PWA code changes. Keep Ponytail's minimal-fix principle where applicable.

For interaction design or UI changes, consult `docs/interaction-patterns.md` when a relevant established pattern exists. It is a reference, not a mandate to add features or refactor. Respect the NEST attribution and licensing notes if reusing its adapted code or styles.

1. Fetch the latest `origin/main` and create a temporary task branch from it.
2. Complete the requested changes and relevant tests, push the task branch, and open a pull request to `main`. Wait for Sienna's acceptance and explicit merge approval.
3. After approval, merge through the pull request, synchronize the phone deployment and shared development baseline, and verify both before cleaning up merged local and remote task branches.
4. When no tasks are active, keep `main` as the only development branch where possible. Retain branches and worktrees with unique code or uncommitted changes. Use the existing Git and deployment workflow.

Direct pushes to `main` are prohibited.

Never commit or push secrets, local databases, user uploads, provider settings, or other sensitive local configuration. If necessary verification fails, report it instead of pushing.
