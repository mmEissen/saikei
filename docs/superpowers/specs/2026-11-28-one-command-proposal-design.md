# One-command proposal (#136)

## Intent

Today the agent asks in chat before an ask-first change, and some commands want a `--confirm TOKEN` round trip. Goal of #135: the agent just runs the command; the change waits as a *proposal* until the user accepts it in the UI. Approval is explicit and in the UI, and the chat needs no token round trip. #136 does this for one command. Grouping (#137), highlighting in the tree (#138) and the skill rewrite (#139) come later.

## Goals

- Ask-first commands run by the CLI (actor AGENT) create a proposal instead of applying:
  `branch`, `move`, `reparent`, `prune`, `restore`, `status ID todo`, `edit title`, `edit goal`, `edit details` without `--append`.
- The command checks the change first: an invalid change (cycle, done parent, missing branch…) prints its error at once and creates nothing.
- Then it blocks until the user answers and prints the result:
  - accepted: the same output as a direct run (e.g. `branch` prints the new id), exit 0;
  - rejected: `Rejected: REASON` (or `Rejected` without a reason), exit 1;
  - stale: `Not applied: the tree changed`, exit 1.
- The UI shows pending proposals in a panel with the tree: summary, Accept, Reject with an optional reason field.
- Accept applies the change only if the tree is unchanged since the proposal. Otherwise the proposal goes stale and nothing changes.
- The UI's own edits stay direct (actor USER).

## Non-goals

- Grouping several commands into one proposal (#137).
- Showing the effect in the tree (#138). The panel shows the summary text only.
- Changing skills or removing `--confirm` (#139).
- `undo`/`redo` (#125 removes them).
- Accepting from the CLI: only the UI accepts.

## Anti-goals

- A change applied without a click in the UI.
- A change applied to a different tree than the one it was proposed on.
- A cross-site page able to accept (the existing `_guard_request` covers POSTs).

## Decisions (user)

- Proposals have their own table and a panel with the tree, not threads (thread #9).
- The ask-first command waits itself; the agent runs it in the background (thread #10).
- Approach 1: store the operation and its arguments, replay it on accept (below).

## Approaches

1. **Store the operation (chosen).** The proposal holds the operation name and its arguments as JSON, a summary, a tree fingerprint, and a status. Accept runs the same core function as the user. Grouping becomes a list of operations. Does not depend on the undo history, so #125 stays free.
2. **Store the row diff.** Dry-run with `history.track`, save before/after rows, and write them on accept if the before-rows still match. Gives #138 its diff for free and checks staleness per row, but ties proposals to the undo machinery #125 removes and writes rows past the core rules.

## Design

### Table `proposal` (migration 0002 or the next free rev)

| column | |
|---|---|
| id | autoincrement, never reused (printed, referenced) |
| operation | e.g. `prune` |
| arguments | JSON, keyword arguments of the core function |
| summary | one line for the UI, e.g. `Prune #12 Foo and 2 sub-branches` |
| fingerprint | hash of the tree when proposed |
| status | pending, accepted, rejected, stale, withdrawn |
| reason | rejection reason, may be empty |
| output | text the command prints on accept (e.g. new branch id); written right after the apply commits |
| waiting_pid | pid of the blocked command (like `Thread.awaiting_pid`) |
| created_at | |

Outside the undo history, like threads: undo never takes back an answer. No rows of `change` change, so the migration need not clear it.

### Fingerprint

Hash of every branch row's columns that make up the tree (id, parent_id, title, goal, details, status, estimate, rank, pruned_at). Any tree change makes pending proposals stale, as agreed in #135.

### Dry run

`core` functions open their own `db.write_session` and call `session.commit()`. A dry-run mode in `db.locked_session` (context variable) makes the commit raise a sentinel after flushing, so the session rolls back. Every validation error is raised before the commit, so a dry run reports exactly the errors a real run would. Owned by `db`; no core function changes.

Operations with a confirmation token (`set_status`, `prune_branch`, `reparent_branch`): the dry run catches the confirmation error, takes its summary and token and stores the token in the arguments (`confirmed`). Accepting the summary is the confirmation; the token also guards that the change is still the same one.

### Propose and wait (`core`)

- `propose(engine, operation, arguments) -> int`: dry-run; on success insert a pending proposal with summary and fingerprint, return its id. Errors propagate unchanged, so the CLI prints them as it does today.
- `await_proposal(engine, id)`: like `await_reply`: set `waiting_pid`, wait on `data_version`, return when the status leaves pending. SIGTERM marks the proposal withdrawn (CLI installs the same handler as `bonsai await`).
- A registry maps operation names to core functions; only those names can be proposed or accepted.

### Accept and reject (`core`, called by `web`)

- `accept_proposal(engine, id)`: under one write lock, compare the fingerprint with the current tree; if it differs mark stale, else run the operation and mark accepted with its result in the same commit. Check and apply must not be split across locks, otherwise a write between them goes unnoticed. The applied change is a normal USER step in the undo history.
- `reject_proposal(engine, id, reason)`.
- A proposal that is not pending refuses both (409 in the UI).

### CLI

Each ask-first command calls `propose`, then `await_proposal`, then prints as above. `status` proposes only for `todo`; `edit details` only without `--append`. `--confirm` keeps working until #139 removes it; under a proposal it is ignored.

### UI

A panel above the tree on the index page, one row per pending proposal whose `waiting_pid` is alive: summary, Accept button, Reject button with a reason field. It re-renders on the existing `tree-changed` event (any commit, so a new proposal shows within half a second). Routes `POST /proposals/<id>/accept` and `/reject` behind the existing htmx/origin guard.

### Release

Until #139 the skills still ask in chat first, so the user would confirm twice. Do not bump the version in `pyproject.toml` before #139 is merged.

## Tests

- core: propose stores summary and fingerprint; invalid change raises and stores nothing; accept applies and returns result; tree change before accept makes it stale and changes nothing; reject stores reason; accept/reject of a non-pending proposal refused; SIGTERM withdraws; each operation in the registry round-trips.
- cli: `branch` waits, prints the new id after accept; rejection prints reason, exit 1.
- browser: proposal appears in the panel, Accept applies and the panel empties; Reject with reason.

## Left to the builder

- Summary wording beyond the plan
- Panel markup and styling within `page.css`.
- Whether the fingerprint is computed in SQL or Python.

## Addendum (2026-11-28, after trying it)

Accepting one proposal made every other waiting proposal stale. Decision (user): one proposal at a time. While a proposal waits for its answer (its command alive), `propose` refuses another with "proposal #N is waiting for the user's answer". Several changes at once come with #137: every ask-first command opens or extends a draft, the first one's output says to finalise it with `bonsai commit`, and `commit` waits for the answer.
