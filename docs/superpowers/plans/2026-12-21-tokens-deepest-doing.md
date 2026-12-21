# Tokens on deepest doing branch (#168) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Main-thread and subagent tokens and time go to the deepest doing branch of whoever spent them; subagent tokens are split by message time.

**Slice of:** `docs/superpowers/plans/2026-12-20-agent-owned-branch.md` Task 5. Spec: `docs/superpowers/specs/2026-12-20-agent-owned-branch-design.md` ("Tokens and time", "Approaches: Subagent tokens").

## Global Constraints
- Totals including sub-branches unchanged (`spans._subtree`).
- Spans and `path_change` written with Core statements, outside the undo history.
- Migration 0029 changes no `branch` rows.
- No code comments. Conventional Commits. `uv run ruff format && uv run ruff check`, `uv run pyright src`, `uv run pytest` before each commit.

## Decisions beyond the spec
- `path_change` holds every change of a holder's current branch, not only `doing`: `ownership.sync_paths(session)` runs at the start of `spans.follow_claims`, which runs before every commit of a locked session (CLI, web, undo, redo). For each holder (main thread of each session with an owned branch; each live subagent claim) whose `current` differs from its latest `path_change`, it inserts a row with `current`. Done, todo, prune, undo and redo are then in the history; the big plan's undo gap closes.
- Sessions without an owned branch: `_target` as today (the claimed branch).

## Review Focus
- A subagent that set its claimed branch done before it stopped: messages after the done go to the claimed branch's nearest doing ancestor in its scope at that time (its claim root if none).
- Re-recording the same agent (SubagentStop twice) replaces its rows, never doubles tokens.
- A message timestamp before the subagent's first `path_change`: the main thread's turn span at that time; none (interrupted turn) → not recorded, as today.
- `sync_paths` on a commit that touches nothing ownership-related writes nothing.
- Main-thread spans of a session without an owned branch: unchanged behaviour (existing tests).

---

### Task 1: Path history follows every commit; main thread spans follow `current`

**Files:** Modify `src/saikei/ownership.py`, `src/saikei/spans.py`; Test `tests/test_ownership.py`, `tests/test_core.py`

**Interfaces:**
- `ownership.sync_paths(session) -> None`.
- `spans._target(session, session_id) -> int | None`: `ownership.current(session, session_id)` when not `None`, else the claimed branch.

- [ ] **Step 1:** Tests:
  - `test_done_records_path_change`: working tree; S doing #6; #6 done → latest main `path_change` is #4.
  - `test_undo_records_path_change`: S doing #4; undo → latest main `path_change` is #2.
  - `test_agent_done_records_path_change`: agent "a" claims #4, doing #6, #6 done → latest agent row #4.
  - `test_sync_writes_nothing_when_unchanged`: count of `path_change` rows unchanged after an unrelated edit (estimate of #3).
  - `test_turn_splits_on_path_change` (spans): S turn started on #2; `set_status(4, doing, session_id=S)` → S's spans `[(2, closed), (4, open)]`.
- [ ] **Step 2:** FAIL. **Step 3:** Implement. **Step 4:** Pass plus full `tests/test_core.py`.
- [ ] **Step 5:** Commit `feat(spans): main thread time follows the doing path (#168)`.

### Task 2: Subagent tokens split by message time

**Files:** Modify `src/saikei/models.py`, `src/saikei/spans.py`; Create `src/saikei/migrations/versions/0029_agent_span_per_branch.py`; Test `tests/test_core.py`, `tests/test_db.py`

**Interfaces:**
- `work_span` unique index `ix_work_span_agent` becomes (`session_id`, `agent_id`, `branch_id`).
- `spans.record_agent(session, session_id, agent_id, transcript_path)`: deletes the agent's spans, then one zero-duration confirmed span per branch: message at t → the agent's latest `path_change` with `at <= t`; none → main thread's turn span at t (today's lookup with t instead of the spawn time); no branch → message dropped.

- [ ] **Step 1:** Tests:
  - `test_agent_tokens_split_by_path`: messages at t1 (before claim), t2 (after claiming #4), t3 (after doing #6), t4 (after #6 done) → output tokens on #2 (main's branch at t1), #4 (t2 + t4), #6 (t3).
  - `test_rerecord_replaces_agent_spans`: recording twice → same rows, same totals.
  - `test_agent_without_claim_unchanged`: agent of a session without owned branch → one row on the session's branch, as today.
  - `test_upgrade_from_0028_agent_index` (db): index columns are (`session_id`, `agent_id`, `branch_id`); rows kept.
- [ ] **Step 2:** FAIL. **Step 3:** Implement. **Step 4:** Pass; full suite.
- [ ] **Step 5:** Commit `feat(spans): subagent tokens follow its doing path (#168)`.
