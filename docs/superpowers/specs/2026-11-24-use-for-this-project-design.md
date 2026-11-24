# Use for this project

Goal: this project can use itself for project management.

## Why
Dogfooding: momo and agents plan saikei's own work in bonsai, so friction shows up in daily use.

## Decisions (momo)
- goals.md goes away; the bonsai tree is the only plan.
- The database is not committed; the tree is not in git (for now).
- `bonsai` goes on PATH via `pipx install --editable .` (until Release ships a real install).
- The bonsai skills load in this repo too, from `src/saikei/claude_plugin/` in place.

## Approaches
- **One-off import script (picked):** throwaway script in the scratchpad builds the tree from goals.md through `core`. No product code.
- `bonsai import FILE` command: real parser + tests for a need nobody has. Rejected.
- Agent issues ~30 `bonsai branch` calls by hand: same result, no checkable script, many confirm round-trips. Rejected.

## Design
- Machine setup (outside the repo): `pipx install --editable .`, then `bonsai plugin install` from that install.
- Import (not committed): `bonsai init` with goals.md's trunk; one branch per item with title, goal text, parent; sibling order = file order (higher in file = higher priority); `- Done` items set done in file order (proxy for completion order); "AI skill" done, "Use for this project" doing. Result checked with `bonsai list --all` against goals.md.
- Repo changes (committed):
  - Delete goals.md.
  - AGENTS.md: one line — the plan lives in bonsai (`bonsai list`, `bonsai ui`); start work with `/bonsai:next-task`.
  - rules/general.md: replace the "Issue tracking" section with a pointer to the bonsai skills.

## Left to the builder
- Exact rank mechanics in the script (use `core` calls, not raw SQL, so the tree obeys the priority rules).
- Mark "Use for this project" done once the above is in and a fresh session here shows `using-bonsai`.
