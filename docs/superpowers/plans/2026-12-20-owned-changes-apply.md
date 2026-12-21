# Owned changes apply at once (#165) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The user marks a branch owned in the web UI; the owning session's changes inside it apply without a draft when nothing outside changes.

**Slice of:** `docs/superpowers/plans/2026-12-20-agent-owned-branch.md` Tasks 1, 4, 6, cut to what #165 needs. Spec: `docs/superpowers/specs/2026-12-20-agent-owned-branch-design.md` ("Ownership", "Owned changes").

**Left to later branches:** `agent_claim`, `path_change`, `document_seen` tables, `Holder` with agent id, subagent scopes and `Held by agent` (#166, #167, #168); notes for every descendant and `await-branch` on a descendant (#166). Here the scope belongs to the session: the subtree of its branch when that branch is owned. Subagents of the session share it until #167.

## Global Constraints
- Only the web UI sets or clears `branch.owned`.
- Migration 0025 adds one column and changes no rows: the undo history stays.
- Replaced-session note: `#X now belongs to the session of #P; stop work on it.`
- `bonsai show` lines: `Owned: yes`, `Owned by #P`.
- No code comments. Conventional Commits. `uv run ruff format && uv run ruff check`, `uv run pyright`, `uv run pytest` before each commit.

## Review Focus
- An owned move that reorders outside branches, or puts an in-scope branch past an outside one: drafted, tree untouched.
- Owned change while a proposal waits: applies; accepting the waiting one ends "Not applied: the tree changed".
- Owned change while a draft is open: applies, does not join; a draft that no longer replays gives `DraftBrokenError` on commit.
- Undo of an owned change and of `set_owned` works from the history.

---

### Task 1: Schema

**Files:** Modify `src/saikei/models.py`; Create `src/saikei/migrations/versions/0025_branch_owned.py`; Test `tests/test_db.py`

- [ ] **Step 1:** Test `test_migration_0025_adds_owned`: a 0024 database upgrades; every branch has `owned` false; `change` rows unchanged.
- [ ] **Step 2:** FAIL.
- [ ] **Step 3:** `Branch.owned: Mapped[bool]` (default and server default false). Generate 0025 with the AGENTS.md command, clean up.
- [ ] **Step 4:** Pass, with the migration round-trip test.
- [ ] **Step 5:** Commit `feat(db): branch owned flag (#165)`.

### Task 2: Scope and owned changes apply at once

**Files:** Create `src/saikei/ownership.py`; Modify `src/saikei/proposals.py`, `src/saikei/cli.py`; Test `tests/test_ownership.py`, `tests/test_proposals.py`, `tests/test_cli.py`

**Interfaces:**
- `ownership.owned_root(session, session_id) -> int | None`: the session's branch if owned and visible.
- `ownership.scope(session, session_id) -> frozenset[int]`: visible subtree of `owned_root`; empty without one.
- `proposals.covers(scope, owned_root, step) -> bool`, rules from spec "Owned changes": `create_branch` parent in scope; `prune_branch` branch in scope, not the root; `restore_branch` target parent in scope; `edit_title`, `edit_goal`, `set_status` to todo: a descendant; `edit_details`, `edit_estimate`: in scope, root included; `move_branch` branch and target in scope; `reparent_branch` branch and new parent in scope.
- `proposals.draft_if_needed(engine, step, session_id: str | None = None) -> Drafted | Applied | None`; `@dataclass(frozen=True) Applied(output: str)`.
- Outside-unchanged check on rows read before and after the replay. Outside = ids not in scope before nor after. Passes when: outside rows keep parent, title, goal, details, status, estimate, pruned_at; visible outside ids keep their rank order; each in-scope id visible before and after has the same set of visible outside ids ranked above it.
- Apply: in `db.batch(engine, label)` (label: the step's summary, recorded as the agent's), replay `[step]` with `new_tokens=True`, check, commit, return `Applied(output)`. Check fails: roll back, fall through to today's path. The step's own error is raised as today. No `_refuse_while_waiting`, no draft for applied steps.
- CLI `_draft` passes `CLAUDE_CODE_SESSION_ID`; on `Applied` prints its output and returns True.

- [ ] **Step 1:** Tests (tree: #2 owned, linked to session S; children #4, #5; #6 under #4; outside #3):
  - `test_scope`: `{2,4,5,6}`; not owned or other session: empty.
  - `test_owned_create_applies`: create under #4 → `Applied` with new id, no draft row, branch exists, history entry by agent.
  - `test_owned_prune_takes_token`: prune #4 (has child) → applied without a proposal.
  - `test_owned_title_of_root_asks`: `edit_title(2)` → `Drafted`.
  - `test_owned_details_of_root_applies`.
  - `test_owned_move_past_outside_asks`: a move of an in-scope branch that changes which outside branches rank above it → `Drafted`, tree unchanged.
  - `test_owned_sort_inside_applies`: move #5 above #4 with no outside row between → applied.
  - `test_owned_applies_while_pending`: pending proposal; owned create applies; accept → stale.
  - `test_owned_applies_while_draft_open`: draft holds one change; owned change applies, draft still holds one change.
  - `test_other_session_asks`: session T → `Drafted`.
  - `test_cli_owned_create_prints_id`: env `CLAUDE_CODE_SESSION_ID=S`, prints id, no draft hint.
- [ ] **Step 2:** FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Pass; full `tests/test_proposals.py`, `tests/test_cli.py`.
- [ ] **Step 5:** Commit `feat(proposals): owned changes apply without a draft (#165)`.

### Task 3: Marking owned, replaced sessions, show lines

**Files:** Modify `src/saikei/core.py`, `src/saikei/web.py`, `src/saikei/layout.py`, `src/saikei/templates/branch.html`, `src/saikei/templates/_label.html`, CSS in `src/saikei/static/`, `src/saikei/notes.py`, `src/saikei/cli.py` (`show`); Test `tests/test_core.py`, `tests/test_web.py`, `tests/test_notes.py`, `tests/test_cli.py`, `tests/test_browser.py`

**Interfaces:**
- `core.set_owned(engine, branch_id, owned: bool) -> None`: tracked write `owned #ID` / `not owned #ID`; on `True` clears `session_id` of every descendant. Visible branches only (`BranchNotFoundError`, `BranchPrunedError`).
- Route `POST /branches/<id>/owned` (form `owned=true|false`), returns the panel like `/estimate`.
- `BranchDetails.owned: bool`, `BranchDetails.owned_by: int | None` (nearest owned ancestor); `layout.Node.owned`.
- `notes.note`: a session with a cursor and no branch gets, once, `#X now belongs to the session of #P; stop work on it.` for each user change after its cursor that cleared its link on #X, with #P the nearest owned ancestor of #X now; the cursor moves.
- `bonsai show`: `Owned: yes` / `Owned by #P` after `Estimate:`.

- [ ] **Step 1:** Tests:
  - `test_set_owned_replaces_descendant_sessions`: #4 linked to T; mark #2 owned → `#4.session_id is None`, #2 keeps S; undo restores both.
  - `test_note_tells_replaced_session`: T's next note equals `#4 now belongs to the session of #2; stop work on it.`; the one after is `None`.
  - `test_show_owned_lines`: `Owned: yes` on #2, `Owned by #2` on #6, neither on #3.
  - web `test_owned_toggle`: post sets and clears the flag; panel shows it pressed.
  - browser `test_owned_toggle_and_badge`: click the toggle in the panel → badge on the tree node (`expect`).
- [ ] **Step 2:** FAIL.
- [ ] **Step 3:** Implement. Toggle: a button with `aria-pressed` next to the estimate trigger, styled like it, disabled when the panel is locked. Badge: small marker in the label, like the estimate pie.
- [ ] **Step 4:** Pass; full `uv run pytest`.
- [ ] **Step 5:** Commit `feat(web): mark a branch agent-owned (#165)`.

### Task 4: Finish
- [ ] Full checks. `bonsai status 165 done` after the user accepts; merging `feat/agent-owned-branch` waits for #155.
