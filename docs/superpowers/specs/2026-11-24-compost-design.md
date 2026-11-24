# Compost

Goal (#33): pruned branches collect in a compost, newest prune first, keeping their sub-branches. The compost opens in the side panel; dragging an entry onto a tree branch puts it back. Part of 0.3.0 "Piles": collections of branches outside the main tree.

## Invariant
The compost only ever holds to-do branches. So done branches never leave the tree, and a restore never touches statuses or done rows.

## Approaches
- **Restore by dropping onto a branch (picked):** the entry becomes that branch's child, placed like a reparent with sub-branches. One drop target kind; order can be adjusted afterwards with a normal drag.
- Drop onto a branch or a row gap: a gap drop would need a parent (old one may be gone) and clamp rules. Rejected as more surface for little gain.
- Pruning partly done branches via a "remainder" branch: good idea, but overloads prune. Split out as #57 "Prune remaining children".

## Design

### Prune (changed)
- Refused when the branch or any visible branch below it is done: `DonePruneError`, "done branches cannot be pruned (#…)". Nothing changes.
- Otherwise as before, plus every doing branch in the pruned subtree becomes to-do. Doing ancestors stay doing.
- `Prune` gains `demoted: tuple[int, ...]`; it is part of the token and the summary ("…; #5, #7 back to todo").

### Compost
- `core.compost(engine) -> list[CompostEntry]`: every branch with `pruned_at` set, newest `pruned_at` first (id descending on ties). Each entry: the branch (`BranchRef`) and its sub-branches as a nested tree, highest priority first, leaving out nested pruned branches (they are entries of their own).
- An older prune inside a newer one stays its own entry; restoring the outer one leaves the inner one in the compost.

### Restore
- Any branch in the compost can be restored: an entry, or a sub-branch inside one (it takes its own sub-branches along; the rest of the entry stays in the compost).
- `core.restore_branch(engine, branch_id, parent_id)`: clears `pruned_at` (set only on entries), sets `parent_id`, then places it like `reparent_branch(..., with_descendants=True)`: a new row directly above the parent's row, its open sub-branches lifted into rows directly above it (`_place`). Statuses unchanged. No confirmation (nothing but the restored subtree changes).
- Errors, nothing changed: `BranchNotFoundError` (either id); `NotInCompostError` "branch N is not in the compost" (it is in the tree); `BranchPrunedError` (parent not visible); `BranchDoneError` (parent done).
- Undo label: `restore #N → #P`.

### CLI
- `bonsai compost`: the entries, newest first, sub-branches indented under their entry (id, title), same table style as `list` where it fits.
- `bonsai restore ID PARENT`: ID is any branch in the compost; no confirm.
- Skills: `using-bonsai` lists both commands (restore: ask the user first, like reparent); `prune` skill says pruned branches go to the compost, can be restored, and done branches cannot be pruned.

### Web
- Legend bar: a "Compost (n)" button opens the compost in `#panel` (`GET /compost`); URL hash `#compost`. The count stays current on tree changes.
- Compost panel: header "Compost" with × close; entries as branch labels (to-do squares) with sub-branches indented; empty state "Nothing pruned". Live refresh on `sse:tree-changed`. Escape and × close it like the details panel. Opening a branch from the tree replaces it with the details panel.
- Drag any label in the compost (an entry or a sub-branch in it) onto a non-done branch in the tree: the target gets the reparent highlight; release posts `POST /compost/<id>/restore` (`parent`) into `#move-status`. Release elsewhere or Escape cancels.
- `#move-status` clears itself 4 s after a message, like `#history-status`.

### Migration 0005
- Every branch in a pruned subtree (the pruned branch and everything below it) becomes to-do. Only when that changes rows, every row of `change` is deleted (AGENTS.md rule). Otherwise only undone entries are deleted: a redo could replay an old prune of done branches.
- Trade-off: a done branch pruned under 0.2 loses its done status; it was pruned, so judged no longer relevant.

## Builder calls
- Exact markup/CSS of the compost panel and the drag ghost; reuse `targetAt` / `reparent-target` from the tree drag where it fits.
- How the legend count is kept live (the legend sits outside the SSE element).
- Tests: core (prune refusal, demotion, compost order/nesting, restore placement and errors), CLI, web routes, migration, browser test for open-compost + drag-restore.
