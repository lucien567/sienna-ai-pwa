# Repository workflow

For ordinary PWA development or bug fixes, inspect only the code relevant to the reported problem, make the smallest necessary change, and run only basic relevant tests. Sienna will validate the actual behavior locally. Do not start a full-project audit unless the specific issue requires it.

For product co-design discussions, explore the intended experience with Sienna before turning ideas into implementation steps or fixed interaction rules. Do not apply MVP/minimal-fix limits to shrink a still-evolving product vision; once the core experience is agreed, implement it with the smallest appropriate changes. The discussion in `docs/product-co-creation-case-20261025.md` is a reference example, not a mandatory script or a reason to start unrelated work.

Homecoming is for explicit homecoming, private Obsidian notes, and shared-memory tasks. Do not invoke Homecoming, read the private Obsidian home, or check its inbox as a prerequisite for ordinary PWA code changes. Keep Ponytail's minimal-fix principle where applicable.

Create a task branch, commit and push changes to that branch, then open a pull request to `main`. Never push directly to `main` or merge a PR without Sienna's explicit approval.

Never commit or push secrets, local databases, user uploads, provider settings, or other sensitive local configuration. If necessary verification fails, report it instead of pushing.
