# Subagent Tokens Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Each subagent's tokens and cost count on the branch that was the focus when it was spawned, background agents that end after the turn included.

**Architecture:** A new SubagentStop hook reads the agent's transcript and upserts one zero-duration, confirmed `work_span` row (new `agent_id` column) on the branch of the session's turn span that holds the agent's first message. The existing sums (`spans.output_tokens`, `spans.cost`, `spans.worked`) pick it up unchanged.

**Tech Stack:** Python, SQLAlchemy Core, Alembic, click, pytest.

**Spec:** `docs/superpowers/specs/2026-11-25-subagent-tokens-design.md`

## Global Constraints

- Agent spans are written with Core statements, like all spans (outside the undo history).
- Hooks are silent and never fail (exit 0, no output).
- Migration 0014 changes no rows, so the `change` table stays.
- Subagent time is not counted: agent spans have `started_at == ended_at`.

## Review Focus

- Hook fires twice for one agent, or a resumed agent ends again → one row with the latest totals, never two.
- Foreground agent ends while its turn is still open (span unconfirmed, `ended_at` null) → it still finds that span's branch.
- Background agent ends after the next prompt dropped an interrupted turn's spans → the agent row survives (it is confirmed), nothing crashes.
- Turn hooks after an agent row exists → `start_turn` / `end_turn` / `follow_focus` neither delete, reopen nor re-measure the agent row.
- Agent transcript with an unpriced model → tokens recorded, cost null, warning logged (same as turns).

---

### Task 1: Record an agent's tokens on its spawn branch

**Files:**
- Modify: `src/saikei/models.py` (`WorkSpan`: add `agent_id`, unique index)
- Create: `src/saikei/migrations/versions/0014_work_span_agent.py` (generate with the AGENTS.md command, `rev_id="0014"`, message `work span agent`; add the "changes no rows" comment like 0013)
- Modify: `src/saikei/spans.py` (`record_agent`, shared sum helper, turn-span lookup ignores agent spans)
- Modify: `src/saikei/core.py` (`record_agent` wrapper)
- Test: `tests/test_core.py` (new `class TestRecordAgent` after `TestEndTurnTokens`)

**Interfaces:**
- Produces: `core.record_agent(engine: sqlalchemy.Engine, session_id: str, agent_id: str, transcript_path: pathlib.Path) -> None` (opens a `db.locked_session`, calls `spans.record_agent`, commits).
- Produces: `spans.record_agent(session: sqlalchemy.orm.Session, session_id: str, agent_id: str, transcript_path: pathlib.Path) -> None`.
- Produces: `WorkSpan.agent_id: Mapped[str | None]`, docstring: "The subagent whose tokens this row holds; ``None`` for a turn span. An agent span has zero duration and is confirmed when recorded." `__table_args__` gains `sqlalchemy.Index("ix_work_span_agent", "session_id", "agent_id", unique=True)`.

- [ ] **Step 1: Write the failing tests**

Use the existing helpers `_turn_span`, `_transcript`, `_usage_line`, `_spans`, `_NOON`. Add a helper `_agent_spans(engine) -> list[models.WorkSpan]` (spans with `agent_id` set). Names and assertions:

- `test_counts_on_branch_of_span_at_first_message`: turn spans `(4, 0, 10)` and `(2, 10, None)`. Agent `"a1"` messages at minute 5 (`output_tokens=3`, `input_tokens=1`) and minute 15 (`output_tokens=5`). After `core.record_agent(engine, "s", "a1", path)`: one agent span with `branch_id == 4`, `session_id == "s"`, `agent_id == "a1"`, tokens `(1, 0, 0, 8)`, `confirmed`, `started_at == ended_at == _NOON + 5 min`, and `cost == pytest.approx((1 * 4 + 8 * 20) / 1e6)` (claude-opus-5-5: $4 in / $20 out per million).
- `test_open_turn_span_counts`: one turn span `(4, 0, None)`, agent message at minute 5 → agent span on branch 4. The turn span is still open and unconfirmed afterwards.
- `test_after_turn_ended_counts_on_spawn_branch`: turn span `(4, 0, 10)` confirmed (set `confirmed=True` in the insert; extend `_turn_span` with a `confirmed: bool = False` parameter), then turn span `(2, 20, 30)`. Agent messages at minutes 5 and 25 → agent span on branch 4 with both messages' tokens.
- `test_refire_replaces_row`: record `"a1"` with one message (`output_tokens=3`), then rewrite the file with a second message added and record again → exactly one agent span, `output_tokens == 8`.
- `test_separate_agents_get_separate_rows`: `"a1"` and `"a2"` (different files) → two agent spans.
- `test_no_span_at_first_message_records_nothing`: turn span `(4, 10, 20)`, agent message at minute 5 → no agent span.
- `test_other_session_span_ignored`: turn span `(4, 0, 10, session_id="other")`, agent message at minute 5 for session `"s"` → no agent span.
- `test_empty_transcript_records_nothing`: no assistant lines → no agent span.
- `test_unreadable_transcript_logs_warning`: missing path → no agent span, no exception, one warning record containing `"could not read transcript"`.
- `test_unknown_model_leaves_cost_unknown`: an agent message with model `"gpt-9"` → `cost is None`, tokens recorded, warning `"no price for model=gpt-9"`.
- `test_agent_span_survives_turn_hooks`: record agent `"a1"` while turn span `(4, 0, None)` is open; then `core.end_turn(engine, "s", path)` with a main transcript, then `core.start_turn(engine, "s")` → the agent span still exists, unchanged tokens and `ended_at`, and `end_turn` did not overwrite its counts.
- `test_counts_in_branch_sums`: after an agent span on branch 4 (`output_tokens=8`) and nothing else, `spans.output_tokens(session, 2)` (A #2 is C #4's parent in `tree_engine`) includes 8 and `spans.worked` is unchanged (zero).

- [ ] **Step 2: Run them to see them fail**

Run: `uv run pytest tests/test_core.py -k TestRecordAgent -n0`
Expected: FAIL, `AttributeError: module 'saikei.core' has no attribute 'record_agent'`.

- [ ] **Step 3: Add the column and migration**

Add `agent_id` and the index to `WorkSpan`. Generate migration 0014 with the AGENTS.md command, then trim it to the `add_column` and `create_index` (and the reverse in `downgrade`). Add the comment: adds a column and changes no rows, so the undo history stays.

- [ ] **Step 4: Implement `spans.record_agent` and `core.record_agent`**

- Extract `_measure(messages: list[transcript.Message]) -> tuple[transcript.Usage, float | None, set[str]]` (usage sum, cost or `None` if any message is unpriced, unpriced model names) from `_record_tokens`. `_record_tokens` uses it per span. Both callers log `no price for model=%s` for each unpriced model, sorted.
- `record_agent`:
  - Reads messages with `transcript.read_messages(path, datetime.datetime.min)`. Returns on none.
  - The first message's timestamp `t` picks the turn span: same `session_id`, `agent_id IS NULL`, `started_at <= t`, and `ended_at IS NULL OR ended_at >= t`. Order by `started_at, id` and take the first, so a split boundary goes to the earlier span, like `_record_tokens`. Returns if none.
  - Upserts with `sqlalchemy.dialects.sqlite.insert(...).on_conflict_do_update(index_elements=["session_id", "agent_id"], set_=...)`. Values: `branch_id`, `session_id`, `agent_id`, `started_at = ended_at = t`, `confirmed=True`, four token counts, `cost`.
  - Wraps the read like `end_turn`: on `OSError`, log a warning `could not read transcript path=%s` and return. Other exceptions propagate to the hook, which logs them.
- `core.record_agent` mirrors `core.end_turn`.
- Update the `WorkSpan` and `spans` module docstrings to mention agent spans.

- [ ] **Step 5: Run the tests**

Run: `uv run pytest tests/test_core.py tests/test_db.py -n0`
Expected: PASS (including the migration/model consistency test in `test_db.py`, if one exists).

- [ ] **Step 6: Lint, type check, commit**

Run: `uv run ruff format && uv run ruff check && uv run pyright` → no errors.

```bash
git add src/saikei/models.py src/saikei/migrations/versions/0014_work_span_agent.py src/saikei/spans.py src/saikei/core.py tests/test_core.py
git commit -m "feat: record subagent tokens on the branch they were spawned for"
```

### Task 2: SubagentStop hook

**Files:**
- Modify: `src/saikei/cli.py` (`hook subagent-stop`; `_record_turn` passes the payload)
- Modify: `src/saikei/claude_plugin/hooks/hooks.json` (add `SubagentStop`)
- Test: `tests/test_cli.py` (`TestHookTurns`), `tests/test_plugin.py` (`test_hooks_registered`)

**Interfaces:**
- Consumes: `core.record_agent(engine, session_id, agent_id, transcript_path)` from Task 1.
- Produces: `bonsai hook subagent-stop`, which reads stdin JSON with `session_id`, `agent_id`, `agent_transcript_path`, `cwd`.

- [ ] **Step 1: Write the failing tests**

- `test_plugin.py::test_hooks_registered`: add `("SubagentStop", "subagent-stop")` to the list.
- `test_cli.py::TestHookTurns::test_subagent_stop_records_agent`: set up branch 2 as doing and run `prompt-submit` with session `s1`. Write an agent transcript in `tmp_path` with one assistant line timestamped now (`models.utc_now()`, `output_tokens=7`). Run `hook subagent-stop` with `{"session_id": "s1", "agent_id": "a1", "agent_transcript_path": ..., "cwd": ...}`. Expect exit 0 and empty output. Expect one span with `agent_id == "a1"`, `branch_id == 2`, `output_tokens == 7`.
- `test_subagent_stop_without_agent_fields`: payload missing `agent_id` or `agent_transcript_path` (parametrize both) → exit 0, empty output, no agent span.

- [ ] **Step 2: Run them to see them fail**

Run: `uv run pytest tests/test_cli.py tests/test_plugin.py -k "hook" -n0`
Expected: FAIL, no such command `subagent-stop`.

- [ ] **Step 3: Implement**

- Change `_record_turn`'s callback to `record(engine: sqlalchemy.Engine, payload: dict[str, object]) -> None`. It keeps parsing stdin, `session_id`, `cwd` and opening the project, and passes the payload dict along. Rename it `_run_hook`. Each command pulls its own fields:
  - prompt-submit: `session_id`.
  - stop: `session_id`, `transcript_path`, through a small `_path(payload, key) -> pathlib.Path | None`.
  - subagent-stop: `session_id`, `agent_id` (must be `str`), `agent_transcript_path`. Missing either of the last two: do nothing.
- Docstring for the new command: "Record a finished subagent's tokens on the branch it was spawned for (SubagentStop hook)."
- In `hooks.json`, add a `SubagentStop` entry in the same form as `Stop`, with command `command -v bonsai >/dev/null 2>&1 && bonsai hook subagent-stop || true`.

- [ ] **Step 4: Run the full suite**

Run: `uv run pytest`
Expected: all pass.

- [ ] **Step 5: Lint, type check, commit**

Run: `uv run ruff format && uv run ruff check && uv run pyright` → no errors.

```bash
git add src/saikei/cli.py src/saikei/claude_plugin/hooks/hooks.json tests/test_cli.py tests/test_plugin.py
git commit -m "feat: SubagentStop hook records subagent tokens"
```

- [ ] **Step 6: Verify the payload in a real session**

Temporarily log the raw SubagentStop stdin, using a throwaway hook in `.claude/settings.local.json` that appends `cat` output to a scratch file. Run one foreground and one background agent. Confirm that `agent_id` and `agent_transcript_path` exist and that the path is `<session>/subagents/agent-<id>.jsonl`, then remove the throwaway hook. If the keys differ, fix `cli.py` and the tests before finishing.
