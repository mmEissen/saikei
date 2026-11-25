# Time Tracking Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Record how long the agent worked on each branch (Claude Code turns) and show it next to the estimate.

**Architecture:** New table `work_span`. Module `saikei/spans.py` owns all span logic and writes only through Core statements on the session's connection, so `history.track` never records spans (undo can't touch them). A `before_commit` listener registered in `db.locked_session` keeps open spans on the current focus after every write (CLI, web, undo/redo all commit through it). Two new hook commands open and close spans.

**Tech Stack:** Python, SQLAlchemy, Alembic, Click, Flask/Jinja, Claude Code plugin hooks.

**Spec:** `docs/superpowers/specs/2026-11-25-time-tracking-design.md`

## Global Constraints

- Times are naive UTC (SQLite drops time zones).
- Span writes never go through ORM objects in a session: Core `insert`/`update`/`delete` on `session.connection()` only.
- Hooks print nothing, always exit 0, do nothing outside a project.
- Duration format: `<1m`, `Nm`, `Nh Nm` (e.g. `45m`, `1h 5m`, `26h 0m`); zero → `-`.
- Measured: `bonsai show` takes 0.43 s, a hook without DB 0.41 s, so opening the DB with alembic upgrade costs ~0.02 s. Hooks use `db.open_database` as is; no upgrade skip.
- Bump version to `0.4.0` in `pyproject.toml` and `claude_plugin/.claude-plugin/plugin.json` (`test_plugin_version` checks they match).
- Commands from AGENTS.md: `uv run pytest`, `uv run ruff format && uv run ruff check`, `uv run pyright`.

## Review Focus

1. A status change by the **user in the web UI** mid-turn moves the open span (same listener; covered by a web-path test in Task 2).
2. **Undo** of a status change moves the open span to the restored focus (Task 2).
3. A hook fed **malformed or empty stdin** exits 0 silently (Task 4).
4. **Pruned sub-branches'** time still counts in the parent's total (Task 3).
5. Two sessions with open spans: a status change moves **both**, each keeping its `session_id` (Task 2).

---

### Task 1: Model, migration, focus, turn start/end

**Files:**
- Modify: `src/saikei/models.py` (rename `_utc_now` → `utc_now`, update its uses; add `WorkSpan`)
- Create: `src/saikei/migrations/versions/0010_work_span.py` (generate per AGENTS.md with `rev_id="0010"`, message `"work span"`; comment in `upgrade`: adds a table and changes no rows, the undo history stays)
- Create: `src/saikei/spans.py`
- Modify: `src/saikei/core.py`
- Test: `tests/test_core.py` (new `class TestTurns`)

**Interfaces:**
- Produces:
  - `models.WorkSpan` (`work_span`, `sqlite_autoincrement`): `id`, `branch_id` FK `branch.id` non-null, `session_id: str`, `started_at: datetime` default `utc_now`, `ended_at: datetime | None`.
  - `spans.focus_id(session: Session) -> int | None`: a branch with `status == doing`, `parent_id` not null, no child with `status == doing`; lowest `(rank, id)`; `None` if none. (Pruning sets doing to todo, so no visibility check.)
  - `spans.start_turn(session: Session, session_id: str) -> None`: delete this session's open spans (`ended_at IS NULL`), then insert an open span on `focus_id` if not `None`.
  - `spans.end_turn(session: Session, session_id: str) -> None`: set `ended_at = utc_now()` on this session's open spans.
  - `core.start_turn(engine, session_id: str) -> None`, `core.end_turn(engine, session_id: str) -> None`: each in `db.locked_session`, then `session.commit()`.

- [ ] **Step 1: Write failing tests** in `TestTurns` (use the `database` fixture tree; set a branch doing with `core.set_status`; read spans with `sqlalchemy.select(models.WorkSpan)`):
  - `test_start_opens_span_on_focus`: C #4 doing → one span, `branch_id == 4`, `session_id == "s1"`, `ended_at is None`.
  - `test_start_without_focus_records_nothing`: nothing doing below trunk → no spans.
  - `test_end_closes_span`: start then end → `ended_at is not None`, `ended_at >= started_at`.
  - `test_start_drops_leftover_open_span`: start, start again (no end) → exactly one span, open.
  - `test_end_only_closes_own_session`: start s1, start s2, end s1 → s2 still open.
  - `test_focus_is_deepest_doing`: A #2 and C #4 doing → focus 4.
  - `test_spans_not_in_undo_history`: start, end → `models.Change` row count unchanged.
- [ ] **Step 2:** `uv run pytest tests/test_core.py -k TestTurns -n0` → FAIL (`AttributeError: start_turn`).
- [ ] **Step 3:** Implement model, migration, `spans.py`, core wrappers.
- [ ] **Step 4:** Same command → PASS; also `uv run pytest tests/test_db.py tests/test_history.py` → PASS.
- [ ] **Step 5:** Commit `feat: work spans and turn start/end in core`.

### Task 2: Keep open spans on the focus after every write

**Files:**
- Modify: `src/saikei/spans.py`, `src/saikei/db.py` (`locked_session`)
- Test: `tests/test_core.py` (new `class TestSpanFollowsFocus`), `tests/test_web.py` (one test)

**Interfaces:**
- Consumes: `spans.focus_id`, `models.WorkSpan`.
- Produces: `spans.follow_focus(session: Session) -> None`: `session.flush()`, compute `focus_id`; for each open span whose `branch_id != focus`: set `ended_at = now`, and if focus is not `None` insert an open span on focus with the same `session_id`. No open spans or all on focus → writes nothing.
- `db.locked_session` registers `sqlalchemy.event.listen(session, "before_commit", spans.follow_focus)` before `BEGIN IMMEDIATE`. It is registered before `history.track`'s listener, so it runs first; Core writes are invisible to history.

- [ ] **Step 1: Write failing tests** in `TestSpanFollowsFocus` (each starts with C #4 doing and `core.start_turn(engine, "s1")`):
  - `test_done_moves_span_to_parent`: `set_status(4, done)` → span on 4 closed; open span on A #2 (promoted to doing when C started, now the focus).
  - `test_switch_focus_splits_span`: `set_status(4, todo)` then `set_status(3, doing)` → spans: 4 closed, then the final open one on 3, all `session_id == "s1"`.
  - `test_unchanged_focus_writes_nothing`: `edit_title(4, "x")` → still one span, open, same id.
  - `test_undo_moves_span`: `set_status(4, todo)`, `set_status(3, doing)`, `core.undo(engine)` → open span on 4 again (latest row).
  - `test_two_sessions_both_move`: also `start_turn("s2")`; switch focus to 3 → one open span on 3 per session.
  - `test_prune_moves_span`: prune C #4 (confirm with token) → no open span on 4.
  - `test_web_status_change_moves_span` in `tests/test_web.py`: through the web client's status POST (as existing status tests do), switch focus → open span follows.
  - `test_undo_history_unchanged_by_split`: the `Change` row for the status change has no `work_span` rows.
- [ ] **Step 2:** `uv run pytest tests/test_core.py -k TestSpanFollowsFocus -n0` → FAIL.
- [ ] **Step 3:** Implement `follow_focus` and register it.
- [ ] **Step 4:** `uv run pytest` (full suite: the listener runs on every commit) → PASS.
- [ ] **Step 5:** Commit `feat: open work spans follow the focus`.

### Task 3: Totals in `bonsai show` and the panel

**Files:**
- Modify: `src/saikei/spans.py`, `src/saikei/core.py` (`BranchDetails`, `get_branch`), `src/saikei/cli.py` (`_format_branch`), `src/saikei/web.py`, `src/saikei/templates/branch.html`, `src/saikei/static/*.css` (the file with `.estimate-trigger`)
- Test: `tests/test_core.py`, `tests/test_cli.py` (`TestShow`), `tests/test_browser.py`

**Interfaces:**
- Produces:
  - `spans.worked(session: Session, branch_id: int) -> datetime.timedelta`: sum of `ended_at - started_at` over closed spans of the branch and all descendants by `parent_id`, pruned included.
  - `core.BranchDetails.worked: datetime.timedelta = datetime.timedelta()` (field after `estimate`).
  - `core.format_worked(worked: datetime.timedelta) -> str`: format from Global Constraints. Registered in `web.py` as template filter `worked`.
- Show line: `Worked: <format_worked>` directly after `Estimate:`.
- Panel: after the estimate trigger, `<span class="worked" title="Agent time, including sub-branches">{{ branch.worked|worked }}</span>`, rendered only when `branch.worked` is non-zero (my call: no `-` clutter in the header). Muted colour, like `.id`.

- [ ] **Step 1: Write failing tests** (insert closed spans directly with explicit `started_at`/`ended_at` through `db.locked_session` + Core insert):
  - `test_format_worked` parametrized: `0s→"-"`, `30s→"<1m"`, `45m→"45m"`, `65m→"1h 5m"`, `26h→"26h 0m"`.
  - `test_worked_sums_descendants`: 10m on C #4, 5m on A #2 → `get_branch(2).worked == 15m`, `get_branch(1).worked == 15m`, `get_branch(3).worked == 0`.
  - `test_worked_counts_pruned_descendants`: 10m on C #4, prune C → `get_branch(2).worked == 10m`.
  - `test_worked_ignores_open_spans`.
  - `test_worked_unchanged_by_undo`: spans, then a status change and `undo` → same total.
  - `TestShow.test_happy_path`: expected output gains `"Worked: -\n"` after `Estimate: -\n`; add `test_worked_line` with a 65m span → `"Worked: 1h 5m\n"`.
  - Browser `test_panel_shows_worked`: a 45m span on #2, open panel of #2 → `.branch-panel .worked` text `45m`; panel of #3 has no `.worked`.
- [ ] **Step 2:** Run the new tests → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** `uv run pytest` → PASS (update other exact-output `show` tests that now include the `Worked:` line).
- [ ] **Step 5:** Commit `feat: agent time in bonsai show and the panel`.

### Task 4: Hook commands, plugin hooks, docs, version

**Files:**
- Modify: `src/saikei/cli.py` (`hook` group), `src/saikei/claude_plugin/hooks/hooks.json`, `src/saikei/claude_plugin/skills/using-bonsai/SKILL.md`, `src/saikei/claude_plugin/.claude-plugin/plugin.json`, `pyproject.toml`
- Test: `tests/test_cli.py` (new `class TestHookTurns`), `tests/test_plugin.py`

**Interfaces:**
- Consumes: `core.start_turn`, `core.end_turn`.
- Produces: `bonsai hook prompt-submit`, `bonsai hook stop`. Each: read stdin as JSON; take `session_id` (str) and `cwd` (fall back to `Path.cwd()`); missing/invalid → return; `db.find_database(cwd)` → `ProjectNotFoundError` → return; open, call core, dispose. Any other `Exception` → `_logger.exception(...)`, return. Never echo.
- `hooks.json` entries (no matcher), same wrapper as SessionStart:
  - `UserPromptSubmit`: `command -v bonsai >/dev/null 2>&1 && bonsai hook prompt-submit || true`
  - `Stop`: `command -v bonsai >/dev/null 2>&1 && bonsai hook stop || true`
- `using-bonsai` SKILL.md, under the Estimate concept: `- **Worked:** agent time on the branch and its sub-branches, measured by the plugin's hooks (prompt to end of turn while the branch is the focus). Shown in \`bonsai show\`. It is agent time, so compare it to estimates as a ratio across branches, not one by one.`
- Version `0.4.0` in `pyproject.toml` and `plugin.json`; run `uv sync` so `saikei.__version__` matches.

- [ ] **Step 1: Write failing tests** in `TestHookTurns` (`project` fixture; set a branch doing first; pass `input=json.dumps({...})` to `CliRunner.invoke`):
  - `test_prompt_submit_then_stop_records_span`: output `""`, exit 0, one closed span with the given `session_id`.
  - `test_outside_project`: `in_tmp_path`, payload with `cwd` = tmp path → exit 0, output `""`.
  - `test_uses_payload_cwd`: invoke from outside, payload `cwd` = project folder → span recorded.
  - parametrized `test_bad_input_is_silent` over `""`, `"not json"`, `"[]"`, `'{"cwd": "."}'` → exit 0, output `""`, no spans.
  - `tests/test_plugin.py::test_hooks_registered`: `hooks.json` has `UserPromptSubmit` and `Stop` commands containing `bonsai hook prompt-submit` / `bonsai hook stop`, and both subcommands exist in `cli.main.commands["hook"]`.
- [ ] **Step 2:** Run them → FAIL.
- [ ] **Step 3:** Implement commands, hooks.json, skill line, version bump.
- [ ] **Step 4:** `uv run pytest && uv run ruff format && uv run ruff check && uv run pyright` → all pass.
- [ ] **Step 5:** Manual check: `echo '{"session_id":"manual","cwd":"'$PWD'"}' | bonsai hook prompt-submit; echo $?` prints `0`, nothing else. Then the same with `stop`; `bonsai show 59` shows `Worked: <1m`.
- [ ] **Step 6:** Commit `feat: hooks record agent time per branch`.
