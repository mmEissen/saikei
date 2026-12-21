# Owner takes up descendants (#166) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The session of an owned branch sets descendants doing along one path without claiming them, waits for their design and plan, and hears the user's changes on every descendant.

**Slice of:** `docs/superpowers/plans/2026-12-20-agent-owned-branch.md` Tasks 1 (`document_seen`, `path_change`), 2, 3 (main thread only), 6 (notes for descendants, await on a descendant). Spec: `docs/superpowers/specs/2026-12-20-agent-owned-branch-design.md` ("Doing path and handover", "Design docs and plans of descendants").

**Left to later branches:** `agent_claim`, `Holder` with agent id, the PreToolUse hook (#167); spans following the current branch, `path_change` rows on done/todo (#168). Here the holder is the session (main thread); `path_change.agent_id` exists but stays `NULL`.

## Global Constraints
- `path_change`, `document_seen` written with Core statements, outside the undo history.
- Migration 0026 changes no `branch` rows: the undo history stays.
- Refusal text: `one doing path: set #C done or todo first`.
- No code comments. Conventional Commits. `uv run ruff format && uv run ruff check`, `uv run pyright`, `uv run pytest` before each commit.

## Decisions beyond the spec
- Doing on an ancestor of the current branch (already doing) changes nothing and keeps the current branch; the big plan let it become current, which would allow a second doing path.
- Another session cannot claim a branch below an owned branch: `BranchClaimedError` with the owner's session (anti-goal "two holders").
- `current` is computed on read (latest `path_change` if still doing and in scope, else its nearest doing ancestor in scope, else the owned branch), so done, todo and undo need no extra rows here.

## Review Focus
- Undo of a doing on a descendant: current falls back to the nearest doing ancestor in scope.
- `bonsai status N doing` with side effects (moves) inside the owned branch applies at once (token of the current tree), not a draft.
- Notes: one sentence per branch with news; the session's own branch first, then ascending ids; the cursor moves once.
- Seen states per branch: attaching #4's plan is not reported back; approving it is reported once, for #4 only.

---

### Task 1: Schema

**Files:** Modify `src/saikei/models.py`; Create `src/saikei/migrations/versions/0026_document_seen_path_change.py`; Test `tests/test_db.py`

**Interfaces:**
- `DocumentSeen(session_id: str, branch_id: int, design: str, plan: str)`, PK (session_id, branch_id), table `document_seen`.
- `PathChange(id, session_id: str, agent_id: str | None, branch_id: int, at: datetime)`, table `path_change`, index (session_id, agent_id, id).
- `SessionCursor.design_seen/plan_seen` dropped.

- [ ] **Step 1:** Test `test_migration_0026_moves_document_seen`: a 0025 database with a cursor (`design_seen="approved"`) for a session holding #2 upgrades to a `document_seen` row `(session, 2, "approved", "")`; `branch` and `change` rows unchanged. Adjust the 0024 test that checks the dropped columns to check them at 0024.
- [ ] **Step 2:** FAIL.
- [ ] **Step 3:** Models; generate 0026 with the AGENTS.md command; add the copy `INSERT INTO document_seen SELECT c.session_id, b.id, coalesce(design_seen,''), coalesce(plan_seen,'') FROM session_cursor c JOIN branch b ON b.session_id = c.session_id`; drop the columns in batch mode.
- [ ] **Step 4:** Pass with the round-trip test.
- [ ] **Step 5:** Commit `feat(db): document seen per branch, path changes (#166)`.

### Task 2: Notes and seen states per branch

**Files:** Modify `src/saikei/notes.py`, `src/saikei/core.py` (`attach_document`), `src/saikei/ownership.py`; Test `tests/test_notes.py`

**Interfaces:**
- `ownership.owner_session(session, branch_id) -> str | None`: the branch's `session_id`, else the `session_id` of its nearest owned ancestor.
- `notes.mark_seen(session, branch, document)`: writes `document_seen` for `owner_session` of the branch.
- `notes._take(session, session_id, branch_ids, *, events_only, events_branch=None)`: one sentence per branch with news, joined by a space; with `events_only`, returns `None` unless `events_branch` (default: any of `branch_ids`) has a decision or user comment.
- `notes.note`: branches = `[own branch]` + the rest of `ownership.scope(session, session_id)` in ascending ids (just the own branch when not owned).

- [ ] **Step 1:** Tests: existing notes tests pass unchanged; `test_note_reports_each_descendant`: #2 owned by S, user retitles #4 and #6 → `"Since your last turn the user changed #4: title. Run bonsai show 4. Since your last turn the user changed #6: title. Run bonsai show 6."`; `test_seen_kept_per_branch`: S attaches #4's design (not reported), user approves it → reported once for #4; #2's seen state untouched; `test_unowned_session_hears_only_its_branch`.
- [ ] **Step 2:** FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Pass.
- [ ] **Step 5:** Commit `feat(notes): report every branch of an owned scope (#166)`.

### Task 3: Doing path

**Files:** Modify `src/saikei/ownership.py`, `src/saikei/core.py` (`set_status`, `_check_claim`), `src/saikei/proposals.py` (`covers`), `src/saikei/cli.py` (`status` errors); Test `tests/test_ownership.py`, `tests/test_cli.py`

**Interfaces:**
- `ownership.current(session, session_id) -> int | None` (see Decisions).
- `ownership.take_path(session, session_id, branch_id) -> bool`: `branch_id` in scope. Current or a descendant of it: inserts `path_change`, returns True. An ancestor of current: False (nothing to do). Else raises `ownership.PathConflictError(current)`.
- `core.set_status(..., session_id)`: doing on a branch in the session's scope calls `take_path` before any change and never claims; an ancestor of current returns an empty `StatusChange`.
- `core._check_claim`: a branch with an owned ancestor whose session is another → `BranchClaimedError(branch, owner session)`.
- `proposals.covers`: `set_status` doing on a descendant is covered (like todo).
- CLI `status` reports `PathConflictError` as a click error.

- [ ] **Step 1:** Tests (#2 owned by S; #4, #5 children; #6 under #4):
  - `test_doing_descendant_does_not_claim`: `set_status(4, doing, session_id=S)` → #4 doing, `session_id is None`, `current == 4`.
  - `test_doing_grandchild_promotes`: doing #6 from current #2 → #4 and #6 doing, current #6.
  - `test_second_path_refused`: after #4 doing, doing #5 → `PathConflictError`, text `one doing path: set #4 done or todo first`, #5 todo.
  - `test_done_moves_current_up`: #6 doing then done → `current == 4`; then #5 still refused until #4 done.
  - `test_undo_falls_back`: #4 doing, undo → `current == 2`.
  - `test_other_session_cannot_claim_descendant`: session T doing #5 → `BranchClaimedError`.
  - `test_owned_doing_with_moves_applies`: #5 todo above #4; S doing #4 via `draft_if_needed` → `Applied`, no draft.
  - CLI: `test_cli_second_path_refused` prints the refusal.
- [ ] **Step 2:** FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Pass, with the claim tests in `tests/test_core.py`.
- [ ] **Step 5:** Commit `feat(core): one doing path inside an owned branch (#166)`.

### Task 4: Await a descendant

**Files:** Modify `src/saikei/notes.py` (`await_note`), `src/saikei/cli.py` (`await-branch` help); Test `tests/test_notes.py`, `tests/test_cli.py`

**Interfaces:**
- `await_note(engine, session_id, branch_id)`: `branch_id` is the session's branch or in its scope, else `NotSessionBranchError`; waits for a decision or user comment on `branch_id`; returns the line for every branch with news.

- [ ] **Step 1:** Tests: `test_await_descendant_returns_on_approval` (thread waits on #4, user approves #4's design → line names #4); `test_await_outside_scope_refused`; existing await tests pass.
- [ ] **Step 2:** FAIL. **Step 3:** Implement. **Step 4:** Pass; full `uv run pytest`.
- [ ] **Step 5:** Commit `feat(notes): await a descendant of an owned branch (#166)`.
