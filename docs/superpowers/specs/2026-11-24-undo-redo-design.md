# Undo/redo

Goal (#26): undo for all actions in the UI, built so upcoming features (restructuring, dragging, compost, details, comments…) get undo without writing undo code of their own.

## Why
The tree is gardened by two people at once: the user in the web UI and the agent through the CLI. Mistakes (wrong drag, wrong status, accidental prune) must be cheap to take back, from either side.

## Goals
- cmd-z / cmd-shift-z in the web UI undo/redo the newest change to the tree.
- One history shared by UI and agent, stored in the database, surviving restarts.
- `bonsai undo` / `bonsai redo` for the agent.
- Every write through `db.write_session` is recorded with no per-feature undo code; a new feature only names its action.

## Non-goals
- Per-actor history ("undo only my changes"). Rejected: an old change may touch rows changed since, needing conflict handling.
- Changing the prune confirmation (prune becomes undoable, but its confirm step stays as is).
- History browser, history limit, undo across schema migrations.

## Anti-goals
- One logical action split into several undo steps by implementation details (flushes, helper calls).
- A write path that silently bypasses the history.
- Breaking native text undo inside the title/goal fields.

## Approaches
- **Transaction-level row diffs in `write_session` (picked).** A session hook collects before/after images of every inserted, updated and deleted row across all flushes of one `write_session`, and stores one history entry at commit. Multi-row effects (rank renumbering, promotions, demotions) are covered automatically.
- Per-action inverse commands. Rejected: every feature writes and tests its own inverse; status and move inverses are messy; fails "hook in easily".
- Whole-table snapshot per change. Rejected: storage grows with tree size × changes, worse once big tables (comments, details) arrive.
- SQLite triggers logging every row. Rejected: per-table triggers in migrations, and grouping into actions still needs the app.

## Design (decided)

### History model
- One linear stack. Undo takes back the newest not-undone entry, whoever made it; redo re-applies the oldest undone entry above it.
- A new change deletes all undone entries (redo is gone), as in any editor.
- Undo/redo themselves are not entries; they flip an entry's undone flag.

### Recording
- `db.write_session(engine, label, actor)` — label is required (e.g. `prune #12`, `status #26 → doing`, `move #25`, `title #26`, `add #52 under #26`). One `write_session` = one entry = one undo step.
- Compound actions (future) run inside one `write_session`, passing the session to helpers, so they stay one step.
- A session that changes no rows writes no entry (e.g. setting the same status).
- Bulk ORM `UPDATE`/`DELETE` statements are invisible to the flush hook: `write_session` raises if one is executed inside it. `create_branch`'s rank shift is rewritten as loaded-row updates.
- Actor: web UI = `user`, CLI = `agent`.

### Undo / redo
- Undo writes each row's before-image back (delete inserted rows, re-insert deleted rows, restore updated columns); redo writes after-images. Runs under the same write lock as other writes.
- Safety check: before applying, current rows must equal the entry's after-images (undo) / before-images (redo). Mismatch (a write outside the history) → refuse, change nothing, report it.
- `updated_at` is restored like any column.

### Web UI
- cmd-z (ctrl-z) undoes; cmd-shift-z (ctrl-shift-z, ctrl-y) redoes. Not while focus is in a text field: there the browser's own text undo applies.
- `POST /undo`, `POST /redo`; same request guard as other writes. No confirmation in the UI, also for agent changes.
- A short message shows what happened: `Undid: prune #12 (agent)` / `Redid: …` / `Nothing to undo`.
- Tree and panel refresh through the existing SSE change event. If the panel's branch disappears, the panel closes (existing behaviour).

### Title/goal saving
- Saves on blur, after 5 s without typing, and on Enter (title). The 500 ms save-while-typing goes.
- On `pagehide` with a changed field focused, the field is sent with `fetch(…, {keepalive: true})` and the `HX-Request` header, so closing/reloading keeps the text.
- A long edit with pauses over 5 s becomes several undo steps; accepted.

### CLI / agent
- `bonsai undo [--confirm TOKEN]`, `bonsai redo [--confirm TOKEN]`; print what was undone/redone.
- Undoing/redoing an agent entry runs straight. Undoing/redoing a user entry exits with the change and a token, like `status` and `prune`; runs with `--confirm TOKEN` after the user's OK. Token fingerprints the entry, so it goes stale if the history moved.
- The using-bonsai skill lists undo/redo of agent changes as free, of user changes as ask-first.

### Branch ids are never reused (decided)
Undoing a create deletes the row; plain `INTEGER PRIMARY KEY` would hand that id out again, but ids are referenced outside the database (commits, agent memory, bonsai references). Migration 0004 rebuilds `branch` with `AUTOINCREMENT` (Alembic batch mode, data kept). Redo re-inserts the row with its original id.

### Writes outside the history (decided)
- Any future migration that changes rows clears the history.
- Otherwise (e.g. manual sqlite edit) the mismatch check refuses with a clear message and keeps refusing; no "skip entry" action.
- Builder's call: `init_project` creating the trunk is not recorded; history starts empty. The history table never records itself.

### Storage
- New table (migration 0004) holding entries: id, label, actor, created_at, undone flag, row diffs (table, primary key, before, after) as JSON.

## Left to the builder
- Exact table/column names and JSON shape of the diffs.
- Where the undo/redo message appears and how long it stays.
- Label wording per action.
- Tests: core (each action undo/redo round-trips to identical rows; redo cleared by new change; bulk statement raises; mismatch refuses), CLI (confirm on user entries), web (endpoints, guard), browser (cmd-z outside vs inside fields, 5 s/blur saves, pagehide save).
