# Token Counts per Branch Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** At `Stop`, record per work span the token counts of the main session's transcript messages in it; show output tokens with worked time in `bonsai show` and the panel.

**Architecture:** New `transcript.py` parses Claude Code transcript JSONL into deduped messages. `spans.end_turn` gets the transcript path from the Stop hook, gives each message to the span whose window holds its timestamp, writes four nullable count columns on `work_span`, then confirms as before. Display sums output tokens over the subtree, like `worked`.

**Tech Stack:** Python 3.14, SQLAlchemy Core on SQLite, Alembic, click, Jinja, pytest + Playwright.

**Spec:** `docs/superpowers/specs/2026-11-25-token-counts-design.md`

## Global Constraints

- Hooks never fail, block, or print: errors are logged, never raised (existing `_record_turn` rules).
- Span writes stay Core statements on the connection (never ORM objects): undo must not touch them.
- Migration `0012` adds columns only, changes no rows, so `change` stays.
- Count columns are `int | None`; None = not measured. Null counts as 0 in totals.
- Usage keys read: `input_tokens`, `cache_creation_input_tokens`, `cache_read_input_tokens`, `output_tokens`.
- Display: `Worked: 2h 10m · 1.4M tokens`; tokens part hidden when 0; `-` when both are 0. Panel `title` = `Agent time and output tokens, including sub-branches`.
- Token format: `<1k` (1–999), `Nk` (rounded, below 999 500), `N.NM` (one decimal) above.
- Lint, format and type check clean: `uv run ruff format && uv run ruff check && uv run pyright`.

## Review Focus

- Transcript line that is valid JSON but lacks `message`, `usage`, `id` or `timestamp`, or has non-int counts: skip the line, keep the rest (Task 1 test `test_skips_malformed_assistant_lines`).
- Transcript file missing or unreadable at Stop: spans stay null, turn still confirmed (Task 2 `test_missing_transcript_still_confirms`).
- Message timestamp exactly on a split boundary: counted once, in the earlier span (Task 2 `test_boundary_message_counted_once`).
- Messages from before this turn (earlier turns in the same transcript) must not count (Task 2 `test_ignores_messages_before_turn`).
- Non-UTC-offset timestamps (`+01:00`) compare correctly against naive-UTC span times (Task 1 `test_timestamp_to_naive_utc`).

---

### Task 1: Transcript parsing

**Files:**
- Create: `src/saikei/transcript.py`
- Test: `tests/test_transcript.py`

**Interfaces:**
- Produces:
  - `@dataclasses.dataclass(frozen=True) class Usage: input: int = 0; cache_creation: int = 0; cache_read: int = 0; output: int = 0`, with `__add__(self, other: Usage) -> Usage`.
  - `@dataclasses.dataclass(frozen=True) class Message: id: str; timestamp: datetime.datetime` (naive UTC) `; usage: Usage`.
  - `read_messages(path: pathlib.Path, since: datetime.datetime) -> list[Message]`: assistant messages with `timestamp >= since`, one per `message.id` (first line wins), file order. Raises `OSError` if the file can't be read; skips bad lines.

- [ ] **Step 1: Write failing tests** in `tests/test_transcript.py`, writing JSONL to `tmp_path`. Helper `_line(id, ts, output=1, **usage) -> str` builds `{"type":"assistant","timestamp":ts,"message":{"id":id,"usage":{...}}}`.
  - `test_reads_usage`: one line with input 2, cache_creation 20, cache_read 30, output 7 → `[Message("m1", datetime(2026,11,25,13,0,0,500000), Usage(2,20,30,7))]` for ts `"2026-11-25T13:00:00.500Z"`.
  - `test_dedupes_by_message_id`: two lines `m1` (same usage) + one `m2` → ids `["m1","m2"]`.
  - `test_skips_other_types`: `{"type":"user",...}` line ignored.
  - `test_since_filter`: messages at 12:59 and 13:01, since 13:00 → only the 13:01 one.
  - `test_skips_malformed_assistant_lines`: `"not json"`, assistant line without `message`, without `usage`, with `"output_tokens":"x"` → all skipped, a valid line after them is returned.
  - `test_timestamp_to_naive_utc`: ts `"2026-11-25T14:00:00+01:00"` → `datetime(2026,11,25,13,0)`.
  - `test_missing_file_raises`: `pytest.raises(OSError)`.
  - `test_usage_add`: `Usage(1,2,3,4) + Usage(1,1,1,1) == Usage(2,3,4,5)`.

- [ ] **Step 2: Run** `uv run pytest tests/test_transcript.py -n0` → FAIL (module missing).

- [ ] **Step 3: Implement `transcript.py`.** Iterate lines; skip cheaply when `'"assistant"'` not in the line before `json.loads`; parse with `datetime.datetime.fromisoformat`, `.astimezone(datetime.UTC).replace(tzinfo=None)`; missing usage keys = 0, non-int values = bad line. Module docstring: what a transcript is and why dedupe (one API message is written as several lines repeating its usage).

- [ ] **Step 4: Run** `uv run pytest tests/test_transcript.py -n0` → PASS; lint/type check clean.

- [ ] **Step 5: Commit** `feat: parse token usage from Claude Code transcripts`.

### Task 2: Record counts at Stop

**Files:**
- Modify: `src/saikei/models.py` (`WorkSpan`), `src/saikei/spans.py` (`end_turn`), `src/saikei/core.py:1365` (`end_turn`), `src/saikei/cli.py:621-655` (`hook_stop`, `_record_turn`)
- Create: `src/saikei/migrations/versions/0012_work_span_tokens.py` (AGENTS.md revision command, `rev_id="0012"`, message `"work span tokens"`; clean up like `0011`, comment that it changes no rows)
- Test: `tests/test_core.py` (span tests class near line 2370), `tests/test_cli.py` (`TestHookTurns`), `tests/test_db.py`

**Interfaces:**
- Consumes: `transcript.read_messages`, `transcript.Usage`, `transcript.Message`.
- Produces:
  - `WorkSpan.input_tokens`, `.cache_creation_tokens`, `.cache_read_tokens`, `.output_tokens`: `Mapped[int | None]`.
  - `spans.end_turn(session, session_id: str, transcript_path: pathlib.Path | None = None) -> None`
  - `core.end_turn(engine, session_id: str, transcript_path: pathlib.Path | None = None) -> None`
  - `_record_turn(record: Callable[[sqlalchemy.Engine, str, pathlib.Path | None], None])` passes `pathlib.Path(payload["transcript_path"])` when it is a str, else None. `hook_prompt_submit` passes `lambda engine, session_id, _: core.start_turn(engine, session_id)`; `hook_stop` passes `core.end_turn`. `core.start_turn` unchanged.

- [ ] **Step 1: Write failing tests.** In `tests/test_core.py`, a helper writes a transcript to `tmp_path` with messages at given naive-UTC times (use the `_line` shape from Task 1). Spans are inserted directly (like `_add_span`, unconfirmed, session `"s"`) to control windows: span A on branch 4 `[12:00, 12:10]` closed, span B on branch 2 `[12:10, open)`. Freeze nothing: B is closed by `end_turn` at now, so put messages in the past relative to now by using times in 2026-01-01.
  - `test_records_counts_per_span`: messages at 12:05 (output 3, input 1) and 12:15 (output 5) → A counts `(1,0,0,3)`, B `(0,0,0,5)`; both confirmed.
  - `test_span_without_messages_gets_zero`: no message in B → B counts `(0,0,0,0)`, not None.
  - `test_boundary_message_counted_once`: message at exactly 12:10 → in A only.
  - `test_ignores_messages_before_turn`: message at 11:00 → no span gets it.
  - `test_missing_transcript_still_confirms`: path to nonexistent file → counts None, spans confirmed.
  - `test_no_transcript_path`: `end_turn(engine, "s")` → counts None, confirmed (existing behaviour).
  - `test_other_session_untouched`: span of session `"t"` stays unconfirmed with None counts.
  In `tests/test_cli.py::TestHookTurns`: `test_stop_records_tokens`: prompt-submit, then write a transcript with one message timestamped now (`datetime.datetime.now(datetime.UTC)` ISO), then stop with `transcript_path` in payload → span `output_tokens` equals the message's; exit 0, empty output.
  In `tests/test_db.py`: `test_upgrade_adds_null_token_counts`: database at `0011` with a span → after upgrade the span's four counts are None and `change` rows kept (follow `test_upgrade_adds_no_estimate_and_keeps_history`).

- [ ] **Step 2: Run** `uv run pytest tests/test_core.py tests/test_cli.py tests/test_db.py -n0 -k "tokens or counts or transcript or boundary or before_turn"` → FAIL.

- [ ] **Step 3: Add the columns and migration 0012.** `test_models_match_migrations` guards they agree.

- [ ] **Step 4: Implement recording in `spans.end_turn`.** Order: close open span (as now); select this session's unconfirmed spans ordered by `started_at`; if `transcript_path` is not None and spans exist, `read_messages(path, since=min(started_at))` inside `try/except OSError` (log at warning, leave counts None); give each message to the first span with `started_at <= ts <= ended_at`; update each span's four counts with its `Usage` sum (zero `Usage` when none); confirm (as now). Thread the path through `core.end_turn` and `cli`.

- [ ] **Step 5: Run** the Step 2 command → PASS; then `uv run pytest` → all pass; lint/type check clean.

- [ ] **Step 6: Commit** `feat: record token counts per span at Stop`.

### Task 3: Show output tokens

**Files:**
- Modify: `src/saikei/spans.py` (`worked`, new `output_tokens`), `src/saikei/core.py:884-898` (`BranchDetails`), `:1042` (`get_branch`), `:1372` (`format_worked` → `format_work`), `src/saikei/cli.py:433`, `src/saikei/web.py:29`, `src/saikei/templates/branch.html:21-23`, `src/saikei/claude_plugin/skills/using-bonsai/SKILL.md:38` (Worked bullet), `src/saikei/claude_plugin/.claude-plugin/plugin.json` and `pyproject.toml` (`0.4.0` → `0.5.0`; run `uv sync` so `uv.lock` follows)
- Test: `tests/test_core.py` (`TestWorked`), `tests/test_cli.py:312`, `tests/test_browser.py:880`

**Interfaces:**
- Consumes: `WorkSpan.output_tokens`.
- Produces:
  - `spans.output_tokens(session, branch_id: int) -> int`: sum over confirmed spans of the subtree, null as 0. Subtree computation extracted into a private helper shared with `worked`.
  - `BranchDetails.tokens: int = 0` (output tokens, branch and sub-branches).
  - `core.format_tokens(tokens: int) -> str` and `core.format_work(worked: datetime.timedelta, tokens: int) -> str` (replaces `format_worked`; its time part keeps the current format).

- [ ] **Step 1: Write failing tests.**
  - `test_format_tokens` parametrized: `500→"<1k"`, `1_000→"1k"`, `12_345→"12k"`, `999_499→"999k"`, `999_500→"1.0M"`, `1_400_000→"1.4M"`, `12_340_000→"12.3M"`.
  - `test_format_work` parametrized: `(0s, 0)→"-"`, `(65m, 0)→"1h 5m"`, `(65m, 1_400_000)→"1h 5m · 1.4M tokens"`, `(0s, 500)→"<1k tokens"`. Existing `test_format_worked` cases move here with `tokens=0`.
  - `test_tokens_sum_descendants`: confirmed spans with output 100 on #4 and 50 on #2, an unconfirmed one with 1000 on #4, one with None on #3 → tokens `{1:150, 2:150, 3:0, 4:100}`.
  - CLI `test_worked_line`: span with `output_tokens=1_400_000` → `"Worked: 1h 5m · 1.4M tokens\n"` in output.
  - Browser `test_panel_shows_worked`: span gets `output_tokens=12_345` → text `"45m · 12k tokens"`, title `"Agent time and output tokens, including sub-branches"`; rest of the test unchanged.

- [ ] **Step 2: Run** those tests → FAIL.

- [ ] **Step 3: Implement.** `get_branch` fills `tokens=spans.output_tokens(...)`; `show` uses `format_work`; template shows the line when `branch.worked or branch.tokens`, renders `format_work(branch.worked, branch.tokens)` (register as filter on the branch or as a global, builder's call) with the new title. Skill bullet: Worked = agent time and output tokens (effort) on the branch and sub-branches, from hooks. Bump versions.

- [ ] **Step 4: Run** `uv run pytest` → all pass; snapshot tests in `test_web.py` updated only if the panel HTML changed (`--snapshot-update`, inspect diff); lint/type check clean.

- [ ] **Step 5: Commit** `feat: show output tokens next to worked time`.

### Task 4: Check against a real session

No code unless a check fails.

- [ ] **Step 1: Speed.** Time `read_messages` on the largest file in `~/.claude/projects/-Users-momo-saikei/*.jsonl` (`uv run python -c` with `time.perf_counter`). Expected: well under 0.5 s. If not, report to the user before optimising.
- [ ] **Step 2: Stop race.** With the branch's code installed for hooks (`uv tool install --force --editable .` or however `bonsai` on PATH resolves; check `command -v bonsai` first and ask before changing it), finish one real turn with #96 as focus, then compare the latest confirmed span's `output_tokens` against the transcript's messages in its window (`sqlite3 .bonsai/*.db`, `read_messages`). Equal → done. Last message missing → report to the user with the numbers; do not fix without their call (spec: decide then).
- [ ] **Step 3: Record** the results in branch #96 details: `bonsai edit details 96 "..." --append`.
