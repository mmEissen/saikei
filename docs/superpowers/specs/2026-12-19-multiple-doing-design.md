# Multiple doing branches (#151)

## Why
Parallel agents (#150 AI ownership) each work their own branch end to end. Today setting a branch `doing` sets every other doing branch back to `todo`, so only one agent can work at a time.

## Rules
- Any number of branches can be `doing`. Setting one `doing` sets no other branch back to `todo`.
- Priority rule: every `doing` branch ranks above all its `todo` siblings.
- Setting `doing`: the branch, and each ancestor that goes from `todo` to `doing`, moves directly above its highest `todo` sibling if that sibling ranks higher (its open descendants lifted above it, see `_place`). Nothing else moves. A change that moves branches needs confirmation, as today.
- Moving: a `todo` branch goes no higher than directly below its lowest `doing` sibling; a `doing` branch goes no lower than directly above its highest `todo` sibling. The move clamps and says why, like the done/parent clamps.
- Reparenting a `doing` branch: it goes above its new `todo` siblings; its new `todo` ancestors become `doing` (and move by the rule); an old ancestor goes back to `todo` only when no `doing` child is left.
- Doing to todo, done, prune: unchanged.
- Existing trees: no migration; the rule holds from the next change that touches the branches.

## Sessions
- Worked time goes only to the branch the session holds. A session without a branch records no time; the global focus (`spans.focus_id`, `core.focus`) goes.
- Session-start hook: when the session holds a branch, the line is `You work on #ID Title`; otherwise no line.
- Skill `next-task` becomes `start-branch`: it takes a branch id and starts work on it (show, estimate, split if too big, `doing`, plan, brainstorm, build, `done`). Without an id it suggests the rank-0 `todo` branch no session holds and waits for the user. The "continue the doing branch" rule goes. The UI launch prompt, the hook's skill list and the eval case follow the rename.
- `using-bonsai` concepts: "One branch is doing (the focus)" becomes the new rule.

## Approaches
- **A (picked): doing moves only above its todo siblings.** Keeps the user's order; each agent's branch stays where the user put it among doing branches.
- B: doing moves to the top open row (today). Order of doing branches follows start time, overriding the user's order.

## Builder notes
- Skill and hook wording changes get micro-tests first (AGENTS.md), within the budget the user gives.
- Browser and CLI texts that say "only focus" (`cli.py` status help) change with the rule.

## Non-goals
Ownership rights (#155), design doc and plan link (#153).
