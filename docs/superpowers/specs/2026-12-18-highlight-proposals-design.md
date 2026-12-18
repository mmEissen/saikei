# Highlight proposed changes (#138)

## Intent

While a proposal waits for the user's answer, the tree shows the tree as it would be after Accept, with new, moved, changed and pruned branches marked, so the user sees the effect before accepting (#135).

## Decisions (user)

- The preview replaces the tree while a proposal is pending. It is read-only: no drag, no inline edits; clicking an existing branch opens its panel; a new branch opens nothing. No toggle to the current tree (thread #12).
- Drafts are not shown, only pending proposals (as in #137).

## Approaches

1. **Replay and diff (chosen).** Replay the proposal's steps in a `db.batch` that rolls back (the code `_check` uses), read the tree in that session, compare with the tree before. Reuses the replay; marks follow every effect, including cascades (status of parents).
2. **Marks from operations only.** Map each step to a mark (`create_branch` → new, `prune_branch` → pruned …). Misses cascades and needs a mapping per operation.
3. **Row diff from the undo history.** Tied to the history #125 removes.

## Design

- **core:** split `tree_nodes` so the read takes a session; `tree_nodes(engine)` stays for normal use.
- **proposals:** `preview(engine, proposal) -> list[layout.Node]` with marks: replay in `db.batch(engine, None)`, read all branches in the batch session, roll back. A proposal that no longer replays gives no preview (the normal tree shows; accept will mark it stale).
- **Marks** (field `mark` on `layout.Node` and `PlacedBranch`, `None` if unchanged):
  - `new`: id did not exist before.
  - `pruned`: visible before, not visible after. Kept in the preview at its old place (parent and rank are unchanged by prune), drawn as a ghost.
  - `moved`: parent changed, or the branch is the `branch_id` of a `move_branch` step. Rank changes alone do not mark (every shifted row would).
  - `changed`: title, goal, details, status or estimate changed.
  - One mark per branch, first that applies in the order above.
- **web:** `render_context` uses the preview when a proposal is pending. The tree container gets a `preview` class; `page.js` skips drag and inline edits there; new branches get no `hx-get`.
- **UI:** a coloured outline per mark, visually hidden text for screen readers (e.g. "new"), a small legend in the proposal panel.

## Non-goals

- Previewing drafts. Linking panel summaries to branches. Showing before and after side by side.

## Tests

- proposals: one test per mark; cascade marks a parent changed; pruned sub-branches marked pruned; a broken proposal gives no preview; preview leaves the database unchanged.
- browser: a pending proposal shows the marks and the legend; dragging in the preview does nothing; after Accept the marks are gone.

## Left to the builder

- Colours, legend markup, ghost styling within `page.css`.
