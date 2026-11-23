# Status changes — design

Goal (from `goals.md`): CLI and UI are able to set the status of a branch.

## Intent

The human (UI) and the agent (CLI) move work through todo → doing → done. Status is not just a field: it carries the priority rules from `Notes.md` (done rows are history at the top, one doing focus, starting work makes it top priority). Setting a status keeps those rules true by itself, and anything with side effects on other branches is confirmed first.

## Approaches

- **Core plans and applies in one call; callers confirm with a plan token (picked).** `core.set_status` computes the change inside its write transaction. If the change needs confirmation and the caller did not pass the matching token, it raises with the plan and writes nothing. CLI and UI share one rule source; no gap between check and write; a plan that changed since it was shown has a new token, so nothing unseen is applied.
- Rejected: the UI decides in JavaScript from the tree's `data-status` / `data-row` (duplicates rules, CLI separate, drift); always confirm when setting doing (breaks "no confirm when nothing else changes"); CLI `--yes` (applies a plan the agent never saw).

## Rules

Effects of `set_status(X, new)`; same status as now → no change.

- **→ doing**
  - X moves to the top open row (directly below the done rows) via the existing move rules, so its open descendants are lifted above it. No move if X is already in the top open row.
  - X's ancestors that are todo become doing (they keep their place).
  - Every other doing branch not on X's path to the trunk and not in X's subtree becomes todo (one focus).
  - Needs confirmation when X moves or any branch becomes todo.
- **→ done**: refused if any visible child is not done (`OpenChildrenError`). X moves to a new row directly below the lowest done row (newest history). No confirmation.
- **done → todo / doing (reopen)**: refused if the parent is done (`BranchDoneError`). Todo: X moves to the top open row, no confirmation. Doing: as "→ doing".
- **doing → todo**: X and its doing descendants become todo; ancestors stay doing; nothing moves. No confirmation.
- The trunk's status can change; it never moves.
- Missing / pruned branch → `BranchNotFoundError` / `BranchPrunedError`. Every refusal changes nothing.

## Design

### Core

```python
@dataclasses.dataclass(frozen=True)
class StatusChange:
    branch_id: int
    status: models.Status
    moves: bool                 # X's row changes
    promoted: tuple[int, ...]   # todo -> doing (ancestors), sorted
    demoted: tuple[int, ...]    # doing -> todo, sorted
    needs_confirm: bool         # property: status is DOING and (moves or demoted)
    token: str                  # property: first 8 hex of sha256 over the fields above

class ConfirmationNeededError(Exception):
    change: StatusChange

def set_status(engine, branch_id, status, *, confirmed: str | None = None) -> StatusChange
```

- Plans inside `db.write_session`. If `needs_confirm` and `confirmed != token` → `ConfirmationNeededError(change)`, rollback. Otherwise applies and returns the change.
- Rank changes reuse `move_branch`'s row logic (shared helper working on the session's rows), not a second implementation.

### CLI

- `bonsai status ID {todo,doing,done} [--confirm TOKEN]`. Silent on success.
- Confirmation needed → exit 1 with the change and the token, e.g. `#12 moves to top priority; #7, #9 back to todo. Run again with --confirm 3fa9c2e1`. No interactive prompt.
- Refusals → exit 1 with the message, like `move`.

### UI

- The panel's status pill becomes three buttons (todo / doing / done), current one marked. `POST /branches/<id>/status` with `status`, optional `confirm`.
- Confirmation needed → `409` with a dialog fragment in the panel: the change in words and Confirm / Cancel. Confirm posts again with `confirm=<token>`. A changed plan answers with a new dialog. `409` is added to htmx `responseHandling` swaps.
- Success → status line shows the result; the tree and panel refresh via the usual SSE `tree-changed`.
- Refusals → `422` in the status line.
- Existing request guard (HX-Request, Origin) covers the new route.

## Non-goals

- Undo (separate goal).
- Pruning (separate goal).
- Shift-drag of whole branches.

## Left to the builder

- Exact wording of the change description (shared by CLI and dialog).
- Dialog markup and styling (native `<dialog>` or inline block in the panel).
