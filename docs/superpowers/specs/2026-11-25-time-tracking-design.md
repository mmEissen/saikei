# Time tracking — design

Branch #59 (under #55 Richer branches: more data on a branch for the AI and human to exchange information).

## Intent

Check estimates against reality. Each branch carries how long the agent actually worked on it, measured by Claude Code hooks, and shows it next to the estimate.

The estimate keeps its meaning (engineer time, see `using-bonsai`). Agent time is much smaller, so the comparison is a ratio across many branches, not a match per branch.

## Goals

- Record agent working time per branch automatically, no agent or user action needed.
- Show it in `bonsai show` and the branch panel, next to the estimate.
- A parent shows its total including sub-branches, so parent estimates can be checked too.

## Non-goals

- Elapsed time in `doing` (wall clock, nights, review waits).
- Human time.
- Time in `bonsai list` (keeps the table narrow).
- Editing or deleting recorded time.
- Agents other than Claude Code.
- Reports or charts of estimate vs actual (later, once data exists).

## Anti-goals

- Undo/redo changing recorded time: time is a measurement, not a plan edit.
- A hook ever blocking or failing the user's prompt, or printing anything into the conversation.
- A database write per tool call.
- Time credited to the wrong branch after a status change mid-turn.

## Approaches

**What to measure**
- **Agent turns from hooks (picked).** `UserPromptSubmit` starts a span, `Stop` ends it. Leaves out the user's thinking time and idle time.
- Time spent in `doing` (rejected: counts nights and waits; not agent work).
- Both (rejected: elapsed time adds little for calibrating estimates; more storage and UI).

**Estimate meaning**
- **Keep engineer time, compare by ratio (picked).** No change to skills or existing estimates.
- Redefine as agent time (rejected by the user).

**Storage**
- **Table `work_span`, written through `db.locked_session` (picked).** Outside undo by construction, like threads.
- Columns on `branch` (rejected: branch rows are in the undo history; a span also needs a session and an open end).

**Attribution across a status change**
- **Split the open span at the change (picked).** `set_status` (and any other core write that changes statuses: prune, reparent, undo/redo) closes open spans at now and reopens them on the new focus.
- Credit the whole turn to the focus at its start or end (rejected: `/next-task` sets doing mid-turn; finishing and offering the next task happen in one turn).

## Design

### Model and migration

`WorkSpan` (`work_span`, autoincrement):
- `id`
- `branch_id`: FK `branch.id`, non-null
- `session_id`: str, the Claude Code session
- `started_at`: datetime, naive UTC (`_utc_now`)
- `ended_at`: datetime | None; None while the turn runs

Migration `0010` adds the table only; changes no rows, so `change` stays.

### Focus

The branch credited is the focus: a non-trunk `doing` branch with no `doing` child, not pruned. If several qualify, the one with the lowest rank (builder's call, should be rare). No focus (only the trunk is doing) → nothing is recorded.

### Hooks

`hooks.json` adds:
- `UserPromptSubmit` → `bonsai hook prompt-submit`
- `Stop` → `bonsai hook stop`

Both wrapped like the existing one (`command -v bonsai … || true`). Each reads the hook JSON from stdin (`session_id`, `cwd`), finds the database from `cwd` (`db.find_database`), does nothing outside a project, prints nothing, always exits 0 (log errors, never raise).

- `prompt-submit`: in one locked session, drop this session's open span if one is left (turn ended without `Stop`, e.g. interrupted), then open a span on the focus if there is one.
- `stop`: close this session's open spans at now.

Interrupted turns (`Stop` does not fire) are lost: the open span is discarded, never counted. Turns started without a prompt (background task notifications) are not counted. Accepted: both undercount, never overcount.

Two sessions working at once each record their own spans on the focus; both count (agent time, like two engineers' hours add up).

Hook speed: `prompt-submit` runs before every prompt. Measured: CLI startup 0.41 s, opening the database with alembic upgrade adds ~0.02 s, so hooks open it normally.

### Splitting at status changes

`spans.follow_focus(session)`, a `before_commit` listener registered in `db.locked_session` (every write commits through it: CLI, web, undo/redo): each open span not on the current focus is closed at now and, if there is a focus, reopened on it with the same `session_id`. Span writes are Core statements on the connection, so `history` never records them. After a leaf is done, its parent is usually the focus, so the rest of that turn counts on the parent. Spans are not tracked by `history`, so undo of the status change does not undo the split (fine: the split is a fact about when work happened).

### Totals

A turn's spans count only once its `Stop` confirms them (`confirmed` column, migration `0011`): spans of a turn that ended without one are dropped at the session's next prompt, so an interrupted turn never adds idle time. Undo refuses to delete a branch that has spans.

`worked(branch)` = sum of `ended_at - started_at` over confirmed spans of the branch and all its descendants (pruned included: work happened). Open spans not counted.

### Display

- `bonsai show`: line `Worked: 1h 23m` after `Estimate:`; `-` when zero. Format: `<1m`, `Nm`, `Nh Nm`. Total includes sub-branches; no separate own-time figure.
- Branch panel: same value on its own line under the title, after a small clock (inline SVG), `title` explains "Agent time, including sub-branches". Hidden when zero.
- Not in `bonsai list`, not on tree labels.

### Docs and release

- `using-bonsai` skill: one line on `Worked:` (agent time from hooks, compare to estimate as a ratio).
- Bump plugin version (`plugin.json`) and package version.

### Tests

- Hook commands: outside project no-op; prompt-submit opens on focus; no focus no span; stop closes; leftover open span dropped on next prompt.
- Split: set_status mid-turn (doing another branch, done) moves the open span; prune/reparent/undo that change the focus do too.
- Totals include descendants; open spans excluded; undo does not change totals.
- `show` formatting; one browser test for the panel value.

## Left to the builder

- Exact placement and styling in the panel header.
- Helper and function names.
