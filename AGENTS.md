# Repository workflow

## Current baseline

The Android release accepted by Sienna includes the API model settings, local reading MCP, Codex and Pi workroom, GitHub version management, isolated preview, and deployment from PRs #86–#91. Start new tasks from the latest `origin/main`. Fetch it and check the current branch, commit, and local changes before choosing or updating a development checkout. The phone's deployed version may lag behind `main`.

Use the same updated development project for Codex and Pi. Keep it separate from the running Android checkout and private data. See [Android setup and recovery](docs/reading-mcp-android.md) for the shared default project and service commands. Preserve dirty worktrees, unique commits, and local development records during cleanup.

## Working agreements

For ordinary PWA development or bug fixes, inspect only the code relevant to the reported problem, make the smallest necessary change, and run only basic relevant tests. Sienna will validate the actual behavior locally. Do not start a full-project audit unless the specific issue requires it.

For product co-design discussions, explore the intended experience with Sienna before turning ideas into implementation steps or fixed interaction rules. Do not apply MVP/minimal-fix limits to shrink a still-evolving product vision; once the core experience is agreed, implement it with the smallest appropriate changes. See `docs/product-co-creation-method-20261025.md` for the concise co-design method and `docs/product-co-creation-case-20261025.md` for the discussion case. Both are references, not mandatory scripts or reasons to start unrelated work.

Homecoming is for explicit homecoming, private Obsidian notes, and shared-memory tasks. Do not invoke Homecoming, read the private Obsidian home, or check its inbox as a prerequisite for ordinary PWA code changes. Keep Ponytail's minimal-fix principle where applicable.

For interaction design or UI changes, consult `docs/interaction-patterns.md` when a relevant established pattern exists. It is a reference, not a mandate to add features or refactor. Respect the NEST attribution and licensing notes if reusing its adapted code or styles.

Create a task branch, commit and push changes to that branch, then open a pull request to `main`. Never push directly to `main` or merge a PR without Sienna's explicit approval.

Never commit or push secrets, local databases, user uploads, provider settings, or other sensitive local configuration. If necessary verification fails, report it instead of pushing.
