# Comments: Await Reply Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The agent blocks on `bonsai await THREAD` until the user replies; while it waits, the UI shows a dot on the thread and on its branch in the tree. (Slice 2 of 2; builds on `docs/superpowers/plans/2026-11-25-comments-threads.md`.)

**Architecture:** `thread.awaiting_pid` (migration `0008`) holds the waiting process's pid. Core `await_reply` sets it, polls `PRAGMA data_version` like the web's SSE stream until a user reply exists, and clears it on every exit path. Views compute `awaiting` = pid set and process alive; panel and tree render a dot from it.

**Tech Stack:** Python 3.14, SQLAlchemy + Alembic, click, Flask + Jinja + htmx, pytest + Playwright.

**Spec:** `docs/superpowers/specs/2026-11-25-comments-design.md` (this slice: `await`, `awaiting_pid`, the dots)

## Global Constraints

- Commands: tests `uv run pytest`, lint `uv run ruff format && uv run ruff check`, types `uv run pyright`. All green before each commit.
- Follow `rules/general.md` and `rules/python.md`.
- `awaiting_pid` writes use `db.locked_session`, never `db.write_session`.
- Migration `0008` only adds the nullable column; keeps the `change` table.
- Dot shown only when `awaiting_pid` is set **and** the process is alive.
- `bonsai await` has no timeout.

## Review Focus

- Await started when the user already replied: returns at once. (Task 1 `test_returns_existing_reply`.)
- Agent replies again after the user's answer, then awaits: waits for a *new* user comment. (Task 1 `test_waits_again_after_agent_reply`.)
- `await` killed with SIGTERM (Claude Code stopping a background task): pid cleared. (Task 2 `test_sigterm_clears_pid`.)
- `await` killed with SIGKILL: stale pid, no dot. (Task 1 `test_awaiting_dead_pid`.)
- Two awaits on one thread, first finishes: does not clear the second's pid. (Task 1 `test_keeps_foreign_pid`.)

---

### Task 1: `awaiting_pid` and `await_reply` in core

**Files:**
- Modify: `src/saikei/models.py` (`Thread.awaiting_pid: Mapped[int | None]`)
- Create: `src/saikei/migrations/versions/0008_thread_awaiting.py` (generate per AGENTS.md, `rev_id="0008"`, message `"thread awaiting"`)
- Modify: `src/saikei/core.py`
- Test: `tests/test_core.py`, `tests/test_db.py`

**Interfaces:**
- Consumes: slice 1's `models.Thread`, `core.ThreadView`, `core.CommentView`, `core.ThreadNotFoundError`.
- Produces:
  - `core.ThreadView.awaiting: bool`.
  - `core._process_alive(pid: int) -> bool`: `os.kill(pid, 0)`; `ProcessLookupError` → False, `PermissionError` → True.
  - `core.await_reply(engine, thread_id: int, *, poll_seconds: float = 0.5) -> tuple[CommentView, ...]`. Raises `ThreadNotFoundError`, `BranchPrunedError` (at start, or when the branch is pruned while waiting).

Semantics: "new replies" = user comments after the thread's last agent comment (all user comments if none). Non-empty at start → return them without setting the pid. Otherwise set `awaiting_pid = os.getpid()` in a `locked_session` commit, then loop: wait for `PRAGMA data_version` to change (dedicated connection polled every `poll_seconds`; no read transaction left open between polls, or the version never changes), re-check replies and prune. In `finally`: clear `awaiting_pid` in a `locked_session` commit only if it still equals our pid.

- [ ] **Step 1: Write failing tests** — `class TestAwaitReply`; run `await_reply` in a `threading.Thread` with `poll_seconds=0.01`, collect result/exception, `join(timeout=5)`; user replies via an engine with `history.actor_option(models.Actor.USER)`:
  - `test_returns_existing_reply`
  - `test_blocks_until_reply`: `wait_for` pid == `os.getpid()` and `get_branch(...).threads[0].awaiting`; user replies → returns `(that comment,)`; pid `None` after.
  - `test_waits_again_after_agent_reply`: user replied, agent replies, await → blocks; new user reply → returns only it.
  - `test_returns_several_replies`: both, oldest first.
  - `test_pruned_while_waiting` → `BranchPrunedError`, pid cleared. `test_pruned_at_start` → `BranchPrunedError`, pid never set. `test_missing_thread` → `ThreadNotFoundError`.
  - `test_keeps_foreign_pid`: overwrite pid while waiting, then reply → other value stays.
  - `test_awaiting_dead_pid`: pid of a finished `subprocess.Popen([sys.executable, "-c", ""])` → `awaiting is False`.
  - `test_not_in_history`: no `change` rows added.
  - `tests/test_db.py`: upgrade to `0008` keeps `change` rows.
- [ ] **Step 2: Run, verify fail** — `uv run pytest tests/test_core.py::TestAwaitReply tests/test_db.py -n0`.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run, verify pass**; full suite.
- [ ] **Step 5: Commit** — `feat: await a reply on a thread`

---

### Task 2: CLI `bonsai await`

**Files:**
- Modify: `src/saikei/cli.py`
- Test: `tests/test_cli.py`

**Interfaces:**
- Consumes: `core.await_reply`.
- Produces: `bonsai await THREAD` → prints reply texts joined by `"\n\n"`, exit 0. Help: "Wait until the user replies on THREAD and print the reply. Blocks without timeout: run it in the background." `ThreadNotFoundError` / `BranchPrunedError` → exit 1 with message. Installs a SIGTERM handler raising `SystemExit(143)` for the call, so `await_reply`'s `finally` runs.

- [ ] **Step 1: Write failing tests** — `class TestAwait`:
  - `test_prints_existing_reply`; `test_prints_several_replies` (`"a\n\nb\n"`); `test_missing_thread` exit 1.
  - `test_sigterm_clears_pid`: `subprocess.Popen([sys.executable, "-c", "from saikei import cli; cli.main()", "await", str(thread_id)], cwd=project)`; `wait_for` pid set in DB; `proc.terminate()`; `proc.wait(5)` non-zero; `awaiting_pid is None`.
- [ ] **Step 2: Run, verify fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run, verify pass**; full suite.
- [ ] **Step 5: Commit** — `feat: bonsai await`

---

### Task 3: Dots in panel and tree

**Files:**
- Modify: `src/saikei/templates/branch.html` (thread dot), `src/saikei/templates/_tree.html` (main tree only, after `label(branch)`), `src/saikei/static/page.css`
- Modify: `src/saikei/layout.py` (`Node.awaiting: bool = False`, `PlacedBranch.awaiting: bool = False`, carried through where `PlacedBranch` is built)
- Modify: `src/saikei/core.py` (`tree_nodes` sets `awaiting` per branch; one query for threads with `awaiting_pid` not null)
- Test: `tests/test_core.py`, `tests/test_web.py`, `tests/test_browser.py`

**Interfaces:**
- Consumes: `ThreadView.awaiting`, `core._process_alive`.
- Produces: markup `<span class="awaiting-dot" role="img" aria-label="AI is waiting for a reply"></span>`, small accent-coloured circle.

- [ ] **Step 1: Write failing tests**: `tests/test_core.py` `test_tree_nodes_awaiting` (live pid → True for that branch only; dead pid → False); `tests/test_web.py` `test_awaiting_dot_only_for_live_pid` for panel and `/tree`; `tests/test_browser.py` `test_tree_dot_follows_await` (`fast_events`; set live pid → dot appears via SSE; clear → gone).
- [ ] **Step 2: Run, verify fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run, verify pass**; full suite.
- [ ] **Step 5: Commit** — `feat: dot while the AI awaits a reply`

---

### Task 4: Skill docs

**Files:**
- Modify: `src/saikei/claude_plugin/skills/using-bonsai/SKILL.md`

- [ ] **Step 1: Edit**: add `bonsai await THREAD` to commands and "free"; guidance: when the answer is needed, run `bonsai await THREAD` in the background (`run_in_background`; foreground Bash times out after 10 minutes); the user sees a dot while it runs.
- [ ] **Step 2: Run** `uv run pytest tests/test_plugin.py` → PASS.
- [ ] **Step 3: Commit** — `docs: bonsai await in the skill`
