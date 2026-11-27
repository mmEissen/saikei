# One-command proposal Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ask-first CLI commands create a proposal, wait for Accept/Reject in the UI, and print the outcome.

**Architecture:** `db` gets a dry-run mode and commit hooks (context variables read by `locked_session`). A new module `proposals.py` owns the `proposal` table logic: registry of operations, fingerprint, propose, await, accept, reject. CLI commands call it; the web UI shows a panel above the tree and accepts or rejects.

**Tech Stack:** Python, SQLAlchemy, Alembic, click, Flask + htmx (SSE), pytest, Playwright.

**Spec:** `docs/superpowers/specs/2026-11-28-one-command-proposal-design.md`

## Global Constraints

- Proposed operations: `branch`, `move`, `reparent`, `prune`, `restore`, `status ID todo`, `edit title`, `edit goal`, `edit details` without `--append`. Everything else stays direct.
- Accepted output: the same text a direct run prints, exit 0. Rejected: `Rejected: REASON` or `Rejected`, exit 1. Stale: `Not applied: the tree changed`, exit 1.
- Statuses: `pending`, `accepted`, `rejected`, `stale`, `withdrawn`.
- Proposal rows are written with Core statements on `session.connection()` (as `spans` does), never as ORM objects in a tracked session: they stay outside the undo history.
- Migration `0016_proposal.py`, `rev_id="0016"`. It changes no rows, so it need not clear `change`.
- Do not bump the version in `pyproject.toml`.
- Accept/reject routes are POSTs behind the existing `_guard_request`.

## Review Focus

- Double-click Accept: the second accept must be refused (409), not mark the accepted proposal stale. → Task 2 `test_accept_twice_refused`.
- Agent's command killed (SIGTERM / dead pid): the proposal disappears from the panel and can no longer be accepted. → Task 2 `test_withdrawn_on_exit`, `test_dead_pid_not_pending`.
- User edits in the UI while a proposal waits: Accept marks stale and changes nothing. → Task 2 `test_stale_after_tree_change`.
- Tree changed between the fingerprint check and the apply: impossible, both run under one write lock. → Task 1 `test_guarded_check_runs_under_lock`.
- Proposal of an operation that needs a token (prune): accept applies without a second confirmation. → Task 2 `test_prune_round_trip`.

---

### Task 1: Dry run and commit hooks in `db`

**Files:**
- Modify: `src/saikei/db.py` (`locked_session`)
- Test: `tests/test_db.py`

**Interfaces:**
- Produces:
  - `class DryRunCommit(Exception)`: raised by a commit inside `dry_run()`.
  - `db.dry_run() -> contextlib.AbstractContextManager[None]`: every `locked_session` opened inside flushes, then raises `DryRunCommit` at commit; the session rolls back.
  - `db.guarded(check: Callable[[Session], None], before_commit: Callable[[Session], None]) -> AbstractContextManager[None]`: the first `locked_session` opened inside calls `check(session)` right after `BEGIN IMMEDIATE` and `before_commit(session)` before its commit. Later sessions in the block are not hooked.
  - Both use `contextvars.ContextVar`; nothing else in `db` changes.

- [ ] **Step 1: Write failing tests** in `tests/test_db.py`:
  - `test_dry_run_changes_nothing`: inside `db.dry_run()`, `core.edit_title(engine, 2, "X")` raises `db.DryRunCommit`; title of #2 unchanged; `change` table has no new row.
  - `test_dry_run_raises_validation_errors`: inside `db.dry_run()`, `core.edit_title(engine, 2, "")` raises `core.EmptyTitleError` (not `DryRunCommit`).
  - `test_guarded_check_refuses`: `check` raises `RuntimeError`; `core.edit_title` inside `guarded` raises it; title unchanged.
  - `test_guarded_before_commit_in_same_commit`: `before_commit` records `session.get(models.Branch, 2).title` into a list; after `core.edit_title(engine, 2, "X")` in the block the list holds `"X"` and the title is `"X"`.
  - `test_guarded_check_runs_under_lock`: in `check`, a second engine's `locked_session` write with `busy_timeout` 0 fails with `sqlite3.OperationalError` "locked".
- [ ] **Step 2: Run** `uv run pytest tests/test_db.py -n0 -k "dry_run or guarded"` → FAIL (`AttributeError: dry_run`).
- [ ] **Step 3: Implement** in `db.py`: two context variables; `locked_session` reads them after `BEGIN IMMEDIATE`, clears the guarded one (so only the first session is hooked), and registers a `before_commit` listener that runs the hook and, in dry run, `session.flush()` then `raise DryRunCommit`.
- [ ] **Step 4: Run** the same command → PASS. Then `uv run pytest tests/test_db.py tests/test_core.py` → PASS.
- [ ] **Step 5: Commit** `feat: dry run and commit hooks for write sessions`.

### Task 2: Proposal table and `proposals` module

**Files:**
- Modify: `src/saikei/models.py` (add `ProposalStatus`, `Proposal`)
- Create: `src/saikei/migrations/versions/0016_proposal.py` (generate with the AGENTS.md command, `rev_id="0016"`, message `"proposal"`, then clean up)
- Create: `src/saikei/proposals.py`
- Modify: `src/saikei/core.py` (extract the `data_version` wait loop of `await_reply` into `db.wait_for_commit` so both waits share it)
- Test: `tests/test_proposals.py`

**Interfaces:**
- Consumes: `db.dry_run`, `db.DryRunCommit`, `db.guarded` (Task 1).
- Produces:
  - `models.ProposalStatus(StrEnum)`: `PENDING="pending"`, `ACCEPTED="accepted"`, `REJECTED="rejected"`, `STALE="stale"`, `WITHDRAWN="withdrawn"`.
  - `models.Proposal`: `id` (autoincrement), `operation: str`, `arguments: JSON dict`, `summary: str`, `fingerprint: str`, `status: ProposalStatus` (default pending), `reason: str` (default `""`), `output: str | None` (text the CLI prints on accept; set after the apply commits), `waiting_pid: int | None`, `created_at`.
  - `proposals.fingerprint(session) -> str`: sha256 hex of every branch row's `(id, parent_id, title, goal, details, status, estimate, rank, pruned_at)` ordered by id.
  - `proposals.OPERATIONS: dict[str, Operation]`, `Operation` = frozen dataclass `(run: Callable[..., object], summary: Callable[[Session, dict], str], output: Callable[[object], str])`. Names: `create_branch`, `move_branch`, `reparent_branch`, `prune_branch`, `restore_branch`, `set_status`, `edit_title`, `edit_goal`, `edit_details`. Arguments are the core function's keyword arguments in JSON (enums as values: `placement`, `status`).
  - `proposals.propose(engine, operation: str, arguments: dict) -> int`: dry-runs `run(engine, **arguments)`; core errors propagate. A `ConfirmationNeededError` / `PruneConfirmationNeededError` / `ReparentConfirmationNeededError` gives the summary and adds `confirmed=token` to the arguments; otherwise `summary(session, arguments)`. Inserts a pending row with the current fingerprint and `waiting_pid=os.getpid()`. Returns the id.
  - `proposals.await_proposal(engine, proposal_id) -> models.Proposal` (detached row): waits until status is not pending and, for accepted, `output` is not `None`. On any exit while still pending (including `SystemExit` from SIGTERM) sets status withdrawn.
  - `proposals.accept(engine, proposal_id) -> models.ProposalStatus`: under `db.guarded`: `check` raises `NotPendingError` if the row is not pending (or its `waiting_pid` is dead), `StaleError` if the fingerprint differs; `before_commit` sets status accepted. After commit writes `output`. On `StaleError` (or any core error while applying) sets status stale in a new session (`WHERE status='pending'`) and returns `STALE`. Returns `ACCEPTED`.
  - `proposals.reject(engine, proposal_id, reason: str) -> None`; raises `NotPendingError` if not pending.
  - `proposals.pending(engine) -> list[models.Proposal]`: pending rows with a live `waiting_pid` (reuse `core._process_alive`, made public as `core.process_alive`), oldest first.
  - `class NotPendingError(Exception)`, `class StaleError(Exception)`.
- Summaries (exact): `Add "TITLE" under #P`, `Move #ID above|below|into the row of #OTHER` (append ` with sub-branches` when set), `Restore #ID under #P`, `Rename #ID to "TITLE"`, `Set goal of #ID: GOAL`, `Replace details of #ID`, `Set #ID to todo`; token operations use the error's summary.
- Outputs: `create_branch` → `str(id)`; `move_branch` → `result.message or ""`; `reparent_branch`/`set_status` → `result.summary or ""`; others `""`.

- [ ] **Step 1: Write failing tests** in `tests/test_proposals.py` (use the `database` fixture; `engine = db.open_database(database)` as agent, `user = db.open_database(database, actor=models.Actor.USER)`):
  - `test_propose_changes_nothing`: `propose(engine, "edit_title", {"branch_id": 2, "title": "X"})` → title of #2 unchanged; row pending with summary `Rename #2 to "X"`.
  - `test_propose_invalid_raises_and_stores_nothing`: `propose(..., {"branch_id": 2, "title": ""})` raises `core.EmptyTitleError`; no proposal rows.
  - `test_accept_applies`: propose then `accept(user, id)` → `ACCEPTED`, title `"X"`, row `output == ""`; latest `change` row has actor `user`.
  - `test_create_branch_output_is_new_id`: accept a `create_branch` proposal → `output` equals the new branch id as text.
  - `test_prune_round_trip`: propose `prune_branch` for #2 → summary equals `core.Prune` summary; accept → #2 pruned.
  - `test_stale_after_tree_change`: propose; `core.edit_goal(user, 3, "g")`; `accept` → `STALE`; title of #2 unchanged.
  - `test_accept_twice_refused`: accept, then accept again raises `NotPendingError`; status stays accepted.
  - `test_reject_stores_reason`: `reject(user, id, "no")` → status rejected, reason `"no"`; accept then raises `NotPendingError`.
  - `test_dead_pid_not_pending`: update `waiting_pid` to a dead pid → `pending()` empty, `accept` raises `NotPendingError`.
  - `test_await_returns_after_accept`: thread accepts after 0.2 s; `await_proposal` returns status accepted.
  - `test_withdrawn_on_exit`: `await_proposal` in a thread interrupted by raising `SystemExit` via a patched `db.wait_for_commit` → status withdrawn.
  - `test_every_operation_round_trips`: parametrised over `OPERATIONS`, one valid argument set each against the fixture tree; propose + accept → `ACCEPTED`.
- [ ] **Step 2: Run** `uv run pytest tests/test_proposals.py -n0` → FAIL (`ModuleNotFoundError: saikei.proposals`).
- [ ] **Step 3: Add model and migration**; run `uv run pytest tests/test_db.py` → PASS (upgrade to head works).
- [ ] **Step 4: Extract `db.wait_for_commit(watcher, version) -> int`** (blocks until `data_version` differs, returns the new one) from `core.await_reply`; `uv run pytest tests/test_core.py -k await` → PASS.
- [ ] **Step 5: Implement `proposals.py`** per Interfaces.
- [ ] **Step 6: Run** `uv run pytest tests/test_proposals.py -n0` → PASS; `uv run pyright` → 0 errors.
- [ ] **Step 7: Commit** `feat: proposals store, accept and reject tree changes`.

### Task 3: CLI commands propose and wait

**Files:**
- Modify: `src/saikei/cli.py` (`branch`, `move`, `reparent`, `status`, `prune`, `restore`, `edit_title`, `edit_goal`, `edit_details`)
- Modify: `tests/conftest.py` (fixture `accept_proposals`)
- Test: `tests/test_cli.py`

**Interfaces:**
- Consumes: `proposals.propose`, `proposals.await_proposal`, `proposals.accept`, `proposals.reject` (Task 2).
- Produces: `conftest.accept_proposals` fixture: a daemon thread that accepts every pending proposal of the `database` fixture as the user every 0.05 s until teardown; the existing CLI tests of the commands above use it.

- [ ] **Step 1: Write failing tests** in `tests/test_cli.py`, class `TestProposals`:
  - `test_branch_prints_id_after_accept` (`accept_proposals`): `bonsai branch 1 "New"` → exit 0, output is the new id; branch exists.
  - `test_rejected_prints_reason`: background thread rejects the first pending proposal with `"later"` → exit 1, output contains `Rejected: later`.
  - `test_stale_prints_not_applied`: background thread edits a goal as user, then accepts → exit 1, output contains `Not applied: the tree changed`.
  - `test_invalid_change_fails_without_proposal`: `bonsai reparent 2 4` (cycle) → error as today, no proposal rows.
  - `test_status_doing_is_direct` and `test_edit_details_append_is_direct`: no proposal rows, change applied.
- [ ] **Step 2: Run** `uv run pytest tests/test_cli.py -n0 -k TestProposals` → FAIL (command applies directly).
- [ ] **Step 3: Implement**: one helper `_propose(engine, operation, arguments) -> None` that calls `propose`, installs the SIGTERM handler as `await_` does, calls `await_proposal`, prints `output` (if non-empty) or exits 1 with the reject/stale text. Each listed command builds its arguments and calls it; core error handling stays as is. `--confirm` is accepted and ignored for proposed commands.
- [ ] **Step 4: Add `accept_proposals`** to `conftest.py`; apply it to existing tests of the listed commands; replace token-flow tests of prune/reparent/status with proposal equivalents (the token is no longer printed by the CLI).
- [ ] **Step 5: Run** `uv run pytest` → PASS; `uv run ruff format && uv run ruff check && uv run pyright` → clean.
- [ ] **Step 6: Commit** `feat: ask-first commands wait for the user's answer`.

### Task 4: Proposal panel in the UI

**Files:**
- Create: `src/saikei/templates/proposals.html`
- Modify: `src/saikei/templates/index.html` (panel above `#tree`), `src/saikei/web.py` (routes), `src/saikei/static/page.css`
- Test: `tests/test_web.py`, `tests/test_browser.py`

**Interfaces:**
- Consumes: `proposals.pending`, `proposals.accept`, `proposals.reject`, `NotPendingError` (Task 2).
- Produces: `GET /proposals` (renders `proposals.html`), `POST /proposals/<id>/accept`, `POST /proposals/<id>/reject` (form field `reason`, may be empty). Accept/reject return the re-rendered panel; `NotPendingError` → 409 with the panel. In `index.html`: `<section id="proposals" aria-label="Proposals" hx-get="/proposals" hx-trigger="sse:tree-changed">` inside `#tree-scroll`, above `#tree`. Each proposal: summary text, button `Accept`, reason input (`aria-label="Reason"`), button `Reject`. Empty list renders nothing visible.

- [ ] **Step 1: Write failing tests**:
  - `tests/test_web.py`: `test_accept_route_applies`, `test_reject_route_stores_reason`, `test_accept_without_htmx_header_forbidden` (403), `test_accept_not_pending_409`.
  - `tests/test_browser.py`: `test_proposal_accept` — a thread runs `proposals.propose` + `await_proposal` for `edit_title` #2 `"X"` with the agent engine; page shows the summary; click `Accept`; `#proposals` empties and the tree label of #2 reads `X`. `test_proposal_reject_with_reason` — fill `Reason` with `"no"`, click `Reject`; the awaiting thread returns status rejected, reason `"no"`.
- [ ] **Step 2: Run** `uv run pytest tests/test_web.py tests/test_browser.py -n0 -k proposal` → FAIL (404).
- [ ] **Step 3: Implement** routes, template, CSS.
- [ ] **Step 4: Run** `uv run pytest` → PASS; lint and pyright clean. Look at it once with a scratch screenshot test (AGENTS.md "Looking at the UI").
- [ ] **Step 5: Commit** `feat: proposal panel with accept and reject`.

## Notes

- The benchmark in `evals/` runs agents against the CLI with no user in the UI; ask-first commands now block there. Adapting the bench is part of #139 (skills), not this plan.
