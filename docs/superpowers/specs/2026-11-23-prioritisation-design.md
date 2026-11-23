# Branch prioritisation — design

Goal (from `goals.md`): a branch can be re-prioritised through dragging in the UI and in the CLI.

## Intent

Reordering priorities is one of the three gardening actions (branch, prune, reorder). The human drags branches up and down the tree; the agent does the same through the CLI. A move changes only what was named, plus what the tree rules force, so the result is predictable for both.

## Goals

- Move a branch to a new row above or below another branch's row, or tie it with that row.
- Same rules in CLI and UI (one core function).
- Drag in the UI, with a keyboard alternative.

## Non-goals

- Status ordering (done > doing > to do, doing below its own to-do descendants): belongs to **Status Changes**.
- Undo: its own branch.
- Pulling children towards their parents (a possible later explicit "tidy" action, never a side effect of a move).
- Remembering moves as lasting pairwise rules.

## Anti-goals

- A move that shifts branches the user did not touch, beyond what the rules force.
- Rewriting history: done branches never change rank.

## Approaches

How the subtree follows a moved branch:

- **Minimal (picked).** Only the moved branch moves, plus descendants that would end up below it; they are stacked directly above it. Interleaving with other branches survives wherever it can; one sentence explains every result.
- Block: the whole subtree moves as one contiguous chunk. Predictable, but destroys every interleaving the subtree had.
- Shift: the subtree moves by the same number of rows. Most faithful, hardest to predict with ties and clamps.
- Constrained optimisation (children pull towards parents, minimal change): rejected for the MVP. Moves become hard to predict, need tuned weights, and would smooth away the crossings that Notes.md uses as a signal of bad splits. Minimal is the optimum of the same model without the pull term.

How a move that would put a branch below its parent is handled:

- **Clamp (picked).** The branch stops directly above its parent.
- Push: parent and ancestors drop with it. Rejected: moves branches the user did not touch.

How the target is named (my call): relative to another branch (`--above/--below/--tie OTHER`), not by row number. Row numbers in `bonsai list` shift after every move; a branch id does not.

## Rules (core)

Terms: *visible* branches are those `core.tree_nodes` returns (not pruned, no pruned ancestor); a *row* is a distinct `rank` among visible branches; lower rank = higher row = higher priority; equal ranks are tied.

A move takes a branch `B`, a placement (`above`, `below`, `tie`) and a target branch `T`:

1. **Refusals** (nothing changes): `B` or `T` missing (`BranchNotFoundError`) or not visible (`BranchPrunedError`); `B` or `T` done (`BranchDoneError`, new message: done branches keep their place); `B` is the trunk (`TrunkMoveError`); `T` is `B`.
2. **Placement:** `above` = a new row directly above `T`'s row; `below` = a new row directly below `T`'s row; `tie` = into `T`'s row. `B` leaves its old row (which disappears if `B` was alone in it).
3. **Lower clamp:** if the placement is at or below `B`'s parent's row, `B` goes to a new row directly above its parent's row instead.
4. **Upper clamp:** if the placement is at or above the lowest done branch's row, `B` goes to a new row directly below it instead. No done branches → no upper limit.
5. **Lift:** visible descendants of `B` that are now at or below `B`'s row are moved into new rows directly above `B`, keeping their order and ties among themselves. All other branches keep their rows. (Lifted descendants are never done: done rows are all above `B` after rule 4 — this assumes done branches form one block at the top, which Status Changes must keep true; until it exists nothing can become done.)
6. Branches that are not visible are ignored by every rule and keep their rank.
7. The result says whether a clamp applied and where `B` ended up, so CLI and UI can report it. A move that changes nothing is not an error.

Ranks are renumbered as needed inside the same write transaction (`db.write_session`); only relative order and equality are meaningful.

Invariant after every move: every visible branch is above its parent; done ranks are unchanged; branches other than `B` and its lifted descendants keep their relative order and ties. Tested with explicit cases (edges: ties left and joined, moves relative to own ancestors and descendants, several done rows, rows disappearing), no randomised tests.

A done branch never has a not-done child: Status Changes will only allow a parent to become done once all its children are done. So the two clamps never conflict.

API: `core.move_branch(engine, branch_id, placement, target_id) -> MoveResult` with `Placement` an enum (`ABOVE`, `BELOW`, `TIE`). `core.step_branch(engine, branch_id, direction)` for the keyboard buttons, `direction` in `UP` (new row above the next row up), `DOWN` (new row below the next row down), `TIE_UP` (into the next row up); it finds the neighbouring row at request time and calls `move_branch` with a branch from that row. At the top or bottom of the movable range it is a no-op reported as clamped.

## CLI

```
bonsai move ID --above OTHER
bonsai move ID --below OTHER
bonsai move ID --tie OTHER
```

Exactly one of the three options (usage error, exit 2, otherwise). Silent on success; when clamped, prints one line saying why (e.g. `placed directly above parent #4`). Refusals exit 1 with the message; no project → the usual "run `bonsai init` first".

## UI

**Drag.** Press on a branch's square or label and move vertically past a small threshold (~4 px) to start a drag; less than that stays a click (opens the panel). While dragging:

- the dragged branch follows the pointer vertically;
- the drop spot is shown: a highlighted row (tie) when the pointer is near a row's centre, a horizontal line (new row) when it is in the gap between rows;
- spots outside the clamps (at or below the parent's row, at or above the lowest done row) are not offered: the indicator stops at the nearest allowed spot;
- Escape or releasing outside the tree cancels;
- live tree refreshes (SSE) are held until the drag ends, then applied.

The SVG marks each branch with its row (`data-row`) so the page can pick a target branch for a drop spot. Drop sends `POST /branches/<id>/move` with `placement` and `target` (a branch in the target row). Pointer events, so touch works too. Done branches and the trunk are not draggable.

**Keyboard / buttons.** The details panel gets three buttons: *Up*, *Down*, *Tie with row above*, posting `POST /branches/<id>/step` with `direction`. Not shown for done branches or the trunk. The save-status line shows clamp messages and errors.

Both endpoints go through the existing request guard (htmx header, same origin). Missing or pruned branch → 404; refusals and invalid form values → 422 with the message in the status line. The tree updates through the existing SSE refresh.

## Notes.md changes

- "Moving a parent moves its subtree with it…" becomes: moving a branch lifts only the descendants that would end up below it; moving a parent down leaves its children where they are.
- Add: done branches never move; their order records the order work was done. To-do and doing branches stay below the done rows.

## Tests

- Core: each placement; ties joined and left; both clamps; lift keeps descendant order and ties; interleaving kept where possible (the `c2, x1, c1, B` example); every refusal with nothing changed; pruned branches ignored; `step_branch` each direction and at the range edges; explicit edge cases for the invariant (see Rules).
- CLI: each option, option exclusivity, clamp message, refusal exit codes.
- Web: both endpoints happy path; 404 / 422 / 403 cases; panel buttons present for to-do, absent for done and trunk.
- Drag behaviour (threshold, indicator, clamped spots, cancel, held refresh): manual check in the browser.

## Left to the builder

Drop-zone geometry (how much of a row counts as "tie" versus "gap"), the drag indicator's styling, how ranks are renumbered, and the exact clamp message wording.
