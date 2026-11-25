# Live Token Updates Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A running turn's time, output tokens and cost update after each tool call.

**Architecture:** An async `PostToolUse` hook re-measures the session's unconfirmed spans
from the transcript and stamps `measured_until` on the open span. Totals count unconfirmed
spans up to that stamp. The next prompt keeps an interrupted turn instead of dropping it.

**Tech Stack:** Python, SQLAlchemy Core, Alembic, click, pytest.

**Spec:** `docs/superpowers/specs/2026-11-25-live-updates-design.md`

## Global Constraints

- Spans are written with Core statements only (never ORM objects), outside undo history.
- Hooks are silent and never fail (`cli._run_hook`).
- Migration 0015 adds a column and changes no rows: `change` stays.
- Commands from AGENTS.md: `uv run pytest`, `uv run ruff format && uv run ruff check`,
  `uv run pyright`.

## Review Focus

- Progress hook after Stop (async ordering): must change nothing. Test in Task 1.
- Progress with an unreadable transcript: tokens unchanged, no exception, hook exits 0.
  Test in Task 1.
- Abandoned session (no later prompt): its time stays at `measured_until`, does not grow
  with the clock. Test in Task 1.
- Focus switch mid-turn: the closed earlier span keeps its time; the new open span gets
  `measured_until`. Test in Task 1.
- Interrupted turn never measured: open span dropped, earlier closed split spans kept.
  Test in Task 2.

---

### Task 1: Measure a running turn (`progress`) and count it in totals

**Files:**
- Modify: `src/saikei/models.py` (`WorkSpan`: add `measured_until`)
- Create: `src/saikei/migrations/versions/0015_work_span_measured_until.py` (AGENTS.md
  migration command, `rev_id="0015"`, message `work span measured until`; header comment
  like 0014: adds a column, changes no rows)
- Modify: `src/saikei/spans.py` (`progress`, `_record_tokens`, `worked`, `output_tokens`,
  `cost`)
- Modify: `src/saikei/core.py` (`progress` wrapper next to `end_turn`)
- Test: `tests/test_core.py` (new `class TestProgress`; change
  `TestWorked.test_ignores_open_spans`, `TestTurns.test_unfinished_turn_not_counted`)

**Interfaces:**
- Produces: `models.WorkSpan.measured_until: Mapped[datetime.datetime | None]`;
  `spans.progress(session, session_id: str, transcript_path: pathlib.Path) -> None`;
  `core.progress(engine, session_id: str, transcript_path: pathlib.Path) -> None`.

- [ ] **Step 1: Write failing tests** in `TestProgress` (use `_turn_span`, `_transcript`,
  `_usage_line`, `_counts`, `_spans`, `_NOON` from `TestEndTurnTokens`):
  - `test_records_running_turn`: spans `(4, 0, 10)` and `(2, 10, None)`, messages at +5
    (output 3) and +15 (output 5); `core.progress(engine, "s", path)` → `_counts == {4:
    (0,0,0,3), 2: (0,0,0,5)}`, no span confirmed, the open span has `measured_until` not
    None and `ended_at` None.
  - `test_totals_include_running_turn`: after the above, `get_branch(4).tokens == 3`,
    `get_branch(2).worked == measured_until - started_at` of the open span, and
    `get_branch(1).tokens == 8`.
  - `test_after_stop_changes_nothing`: `end_turn(engine, "s", path)`, then a transcript with
    one more message, `progress` → `_counts` equal to those after `end_turn`.
  - `test_unreadable_transcript_keeps_counts`: `progress` with a missing path does not raise,
    counts stay None.
  - `test_time_stops_at_last_progress`: progress, then `get_branch(2).worked` read twice
    across a `time.sleep(0.01)` → equal.
- [ ] **Step 2: Change existing tests**: `test_ignores_open_spans` → open span without
  `measured_until` counts 0 (rename `test_unmeasured_open_span_counts_nothing`);
  `test_unfinished_turn_not_counted` stays valid (no progress ran) — keep it.
- [ ] **Step 3: Run** `uv run pytest tests/test_core.py -k "Progress or Worked or Turns"` →
  new tests FAIL (`progress` missing).
- [ ] **Step 4: Implement.**
  - Column + migration 0015.
  - `_record_tokens(connection, session_id, transcript_path, until: datetime.datetime)`:
    window end of a span is `span.ended_at or until`. `end_turn` passes `models.utc_now()`
    (its spans are all closed by then, so unchanged behaviour).
  - `spans.progress`: inside a savepoint like `end_turn` (log and roll back on `OSError` /
    other exceptions), `now = utc_now()`, `_record_tokens(..., until=now)`, then set
    `measured_until=now` on the session's unconfirmed span with `ended_at` null. No
    unconfirmed spans → no-op.
  - Totals drop the `_span.c.confirmed` filter. `worked` sums
    `(ended_at or measured_until) - started_at` per row, skipping rows with neither.
  - Update docstrings (`WorkSpan`, `worked`, `output_tokens`, `cost`): running turns count
    up to their last measurement.
- [ ] **Step 5: Run** the Step 3 command, then `uv run pytest` → PASS.
- [ ] **Step 6: Commit** `feat: progress measures a running turn`.

### Task 2: Keep interrupted turns

**Files:**
- Modify: `src/saikei/spans.py` (`start_turn`, docstrings of `start_turn`, `record_agent`,
  `WorkSpan` in `models.py`)
- Test: `tests/test_core.py` (`TestTurns`)

**Interfaces:**
- Consumes: `measured_until` from Task 1.

- [ ] **Step 1: Write failing tests** in `TestTurns`:
  - `test_interrupted_turn_kept_at_last_progress`: turn span on 4 started at `_NOON`,
    `measured_until = _NOON + 5 min` (set directly), `start_turn(engine, "s1")` → that span
    `confirmed`, `ended_at == _NOON + 5 min`, `get_branch(4).worked == 5 min`.
  - `test_interrupted_unmeasured_span_dropped`: closed span `(4, 0, 10)` and open span on 2
    without `measured_until`, both unconfirmed; `start_turn` → only the span on 4 remains
    (confirmed, 10 min); the new turn's span is the only other row.
- [ ] **Step 2: Remove** `test_interrupted_turn_dropped_at_next_prompt`; adapt
  `test_start_drops_leftover_open_span` to the unmeasured case (or drop it as covered).
- [ ] **Step 3: Run** `uv run pytest tests/test_core.py -k Turns` → new tests FAIL.
- [ ] **Step 4: Implement** in `start_turn`, replacing the delete: update unconfirmed spans
  of the session `ended_at = coalesce(ended_at, measured_until)`, delete those still with
  null `ended_at`, confirm the rest; then open the new span as before.
- [ ] **Step 5: Run** `uv run pytest` → PASS.
- [ ] **Step 6: Commit** `feat: an interrupted turn counts up to its last progress`.

### Task 3: `bonsai hook progress` on PostToolUse

**Files:**
- Modify: `src/saikei/cli.py` (`hook_progress` next to `hook_stop`)
- Modify: `src/saikei/claude_plugin/hooks/hooks.json`
- Modify: `src/saikei/claude_plugin/skills/using-bonsai/SKILL.md` (Worked line: "updated
  after each tool call while a turn runs")
- Test: `tests/test_cli.py`, `tests/test_plugin.py`

**Interfaces:**
- Consumes: `core.progress(engine, session_id, transcript_path)` from Task 1.

- [ ] **Step 1: Write failing tests**:
  - `test_plugin.py::test_hooks_registered`: add `("PostToolUse", "progress")`; new
    `test_progress_hook_is_async`: `hooks["PostToolUse"][0]["hooks"][0]["async"] is True`.
  - `test_cli.py`: `test_progress_hook_records_running_tokens`, in the style of the existing
    stop-hook token test: `prompt-submit`, then `progress` with `transcript_path` holding
    one message (output 7) → exit 0, `core.get_branch(engine, focus).tokens == 7`.
  - `test_progress_hook_without_transcript_path`: exit 0, no output.
- [ ] **Step 2: Run** `uv run pytest tests/test_cli.py tests/test_plugin.py -k "progress or
  hooks_registered"` → FAIL.
- [ ] **Step 3: Implement** `hook progress` (docstring: "Record the running turn's tokens so
  far (PostToolUse hook)."): calls `core.progress` only when `_path(payload,
  "transcript_path")` is not None. Add to `hooks.json`:
  `"PostToolUse": [{"hooks": [{"type": "command", "async": true, "command": "command -v bonsai >/dev/null 2>&1 && bonsai hook progress || true"}]}]`.
  Update the SKILL.md Worked line.
- [ ] **Step 4: Run** `uv run pytest && uv run ruff format && uv run ruff check && uv run
  pyright` → all pass.
- [ ] **Step 5: Commit** `feat: PostToolUse hook updates tokens while a turn runs`.
