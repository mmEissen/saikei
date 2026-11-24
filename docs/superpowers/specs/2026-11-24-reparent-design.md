# Reparent

Goal (#29): branches can be restructured by giving them a new parent. Both the user (web UI) and the agent (CLI) do it.

## Why
The tree is planned just in time; splits and captures land branches in the wrong place. Today a branch's parent is fixed at creation, so fixing the shape means prune + recreate, which loses ids and history.

## Goals / non-goals
- Goal: change a branch's parent from CLI and UI, keeping every tree rule true (child above parent, one doing path, done rows fixed, no cycles).
- Non-goal: shift-drag of a whole subtree's visuals (#25). Reparent moves the subtree logically either way.
- Non-goal: reparenting several branches at once.
- Non-goal (for now): reparenting done branches, in CLI or UI. Done branches stay undraggable.
- Anti-goal: tree-shape changes hidden inside `bonsai move`. Priority and structure stay separate verbs in the CLI.

## Approaches
CLI:
- **`bonsai reparent ID PARENT` (picked).** Structure distinct from priority; no ambiguity between "under" and "below".
- `bonsai move ID --under PARENT`: one verb, but "under"/"below" read alike and mix structure with priority. Rejected by user.

UI:
- **Drag onto a node reparents, drag next to a node in its row ties, drag into a gap makes a new row (picked, user's idea).** One gesture for all rearranging.
- Editable Parent field in the panel: keyboard-friendly but separate from drag. Not picked.
- Both: more work now. Not picked.

## Rules (core)
`core.reparent_branch(engine, branch_id, parent_id, *, confirmed=None) -> Reparent`

- Errors, nothing changed: branch or parent not found; either not visible (pruned); branch is the trunk; new parent is the branch itself or one of its descendants (cycle); branch is done (done branches are not reparented, for now: their rows never move, so "child above parent" could break); new parent is done (`BranchDoneError`).
- New parent equal to current parent: no change, returns a `Reparent` with nothing to do.
- Rank: the branch goes into a new row directly above the new parent's row, its descendants lifted above it in order (reuse `_place`, as `create_branch` does).
- Status: only when the branch is doing.
  - Old ancestors not on the new path to the trunk go back to todo.
  - New ancestors that are todo become doing.
  - Shared ancestors (at least the trunk) stay doing.
  - Todo branches change no status.
- Confirmation: needed when any status changes. `Reparent` is a frozen dataclass like `StatusChange`/`Prune`: `branch_id`, `parent_id`, `promoted`, `demoted` (ascending ids), `token` (sha256 fingerprint of those fields, 8 hex), `summary` (e.g. `#12, #7 back to todo; #20 now doing`). Missing/wrong token with status changes → `ReparentConfirmationNeededError(reparent)`, nothing changed.
- One `write_session` labelled `reparent #ID → #PARENT`, so undo/redo covers it.

## CLI
`bonsai reparent ID PARENT [--confirm TOKEN]`, same error/confirm output pattern as `status` and `prune`. Errors print and exit non-zero.

## Web
- `POST /branches/<id>/parent` with `parent` (and optional `confirm`). Responds into `#move-status` like `/move`.
- Needs confirm: status line shows the summary with Confirm / Cancel buttons; Confirm reposts with the token, Cancel clears the line. Errors show in the line like move errors.
- Drag (`page.js`):
  - The dragged node follows the pointer in x and y (today: y only).
  - Reparent targets: hit zone is a node's square plus its label. Not targets: the branch itself, its descendants, done branches, the current parent. Hovering a valid target highlights it (no row/gap indicator).
  - Elsewhere: today's tie/gap drop spots and clamps, unchanged.
  - Escape cancels as today; live refresh waits for the drag as today.

## Agent docs
- `using-bonsai` skill: add `bonsai reparent ID PARENT [--confirm TOKEN]` to commands, list it under "ask the user first".
- `split`/`capture`/`prioritise` skills: mention reparent where restructuring fits (builder's call where).

## Tests
- Core: each error (incl. done branch, done parent, cycle); rank placement (branch from above/below the new parent, with descendants lifted); doing-branch promote/demote and shared ancestors; token required and stale token rejected; same parent no-op; undo restores parent, rank and statuses.
- CLI: success, confirm flow, an error.
- Web: endpoint success, 409-style confirm, error.
- Browser (all three engines): drag onto a node reparents; drag next to a node in a row still ties; invalid target (descendant) does not reparent.

## Left to the builder
- Exact highlight style of a reparent target (use existing palette).
- HTTP status code for "needs confirm" (match prune/status).
- Wording of messages.
