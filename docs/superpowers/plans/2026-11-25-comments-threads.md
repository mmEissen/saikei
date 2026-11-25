# Comments: Threads Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Branches hold threads of comments by user and agent; the agent writes and reads them through the CLI, the user in the branch panel. (Slice 1 of 2; `bonsai await` and the waiting dot come in `docs/superpowers/plans/2026-11-25-comments-await.md`.)

**Architecture:** Two new tables (`thread`, `comment`) written only through `db.locked_session`, so the undo history never sees them. Core gains thread functions; CLI adds `comment` / `reply` and threads in `show`; the panel renders threads with per-thread reply boxes.

**Tech Stack:** Python 3.14, SQLAlchemy + Alembic, click, Flask + Jinja + htmx, pytest + Playwright.

**Spec:** `docs/superpowers/specs/2026-11-25-comments-design.md` (this slice: everything except `await`, `awaiting_pid` and the dots)

## Global Constraints

- Commands: tests `uv run pytest`, lint `uv run ruff format && uv run ruff check`, types `uv run pyright`. All green before each commit.
- Follow `rules/general.md` and `rules/python.md`.
- Thread and comment writes use `db.locked_session`, never `db.write_session`: no `change` rows for them, ever.
- Thread and comment ids: `sqlite_autoincrement=True` (never reused).
- Author = `history.actor(session)` (web engine → `user`, CLI → `agent`).
- Comment text must be non-empty after `strip()`; stored as given.
- Migration `0007` only creates tables; keeps the `change` table.
- Threads/comments are never deleted by any code path.
- Enter sends, Shift+Enter inserts a newline (comment textareas).

## Review Focus

- Undo of creating a *different* branch while another branch has threads: still works (refusal only for the branch with threads). (Task 2 `test_undo_create_of_branch_without_threads_still_works`.)
- Comment spanning several lines in `show`: printed intact under its author line. (Task 3 `test_threads` uses a two-line comment.)
- Comment text with raw HTML: escaped in the panel. (Task 4 `test_comment_escapes_raw_html`.)
- Shift+Enter in a reply box: newline, nothing sent; Enter on whitespace-only text: nothing sent. (Task 4 browser `test_comment_keys`.)

---

### Task 1: Model, migration, threads in core

**Files:**
- Modify: `src/saikei/models.py` (new `Thread`, `Comment` after `Branch`)
- Create: `src/saikei/migrations/versions/0007_threads.py` (generate per AGENTS.md, `rev_id="0007"`, message `"threads"`; clean up; comment that it changes no rows so `change` stays)
- Modify: `src/saikei/core.py` (errors near the other errors; views after `BranchDetails`; functions after `edit_details`; `get_branch` fills `threads`)
- Test: `tests/test_core.py`, `tests/test_db.py`

**Interfaces:**
- Produces:
  - `models.Thread`: `id`, `branch_id: int` (FK `branch.id`), `created_at`.
  - `models.Comment`: `id`, `thread_id: int` (FK `thread.id`), `author: models.Actor` (same `sqlalchemy.Enum(..., native_enum=False, values_callable=_enum_values)` as `Change.actor`), `text: str`, `created_at`.
  - `core.ThreadNotFoundError(Exception)` (message `f"no thread #{id}"`), `core.EmptyCommentError(ValueError)` (message `"comment is empty"`).
  - `core.CommentView(id: int, author: models.Actor, text: str, created_at: datetime.datetime)`, `core.ThreadView(id: int, comments: tuple[CommentView, ...])`; frozen dataclasses.
  - `core.BranchDetails.threads: tuple[ThreadView, ...]` (oldest first; comments oldest first).
  - `core.start_thread(engine, branch_id: int, text: str) -> int` (thread id).
  - `core.reply(engine, thread_id: int, text: str) -> int` (comment id).

- [ ] **Step 1: Write failing tests** — `tests/test_core.py`, `class TestThreads` (fixtures `project_engine`, `tree`):
  - `test_start_thread`: returns id; `get_branch(A).threads == (ThreadView(id, (CommentView(..., author=Actor.AGENT, text="Q?"),)),)` (compare fields, not `created_at`).
  - `test_reply_appends`: two comments in order.
  - `test_threads_oldest_first`: two threads in creation order.
  - `test_web_engine_author_is_user`: engine with `history.actor_option(models.Actor.USER)` (as `TestRecording.test_web_engine_records_user` in `tests/test_history.py` builds it) → author `USER`.
  - `test_empty_text_refused`: `"  \n"` → `EmptyCommentError` for both functions, nothing stored.
  - `test_missing_branch` → `BranchNotFoundError`; `test_pruned_branch` (start and reply on a pruned branch) → `BranchPrunedError`; `test_missing_thread` → `ThreadNotFoundError`.
  - `test_done_branch_allowed`.
  - `test_not_in_history`: `change` row count unchanged after start/reply.
  - `tests/test_db.py`: existing database upgrades to `0007`; `change` rows kept (mirror the 0006 upgrade test).

- [ ] **Step 2: Run, verify they fail** — `uv run pytest tests/test_core.py::TestThreads tests/test_db.py -n0` → FAIL (missing attributes).

- [ ] **Step 3: Implement** models, migration, core per Interfaces. Branch checks: reuse `_editable_branch` (missing/pruned). `reply` loads the thread (`ThreadNotFoundError`), then `_editable_branch(session, thread.branch_id)`. Validate text before opening the session.

- [ ] **Step 4: Run, verify pass** — same command → PASS; then full `uv run pytest`.

- [ ] **Step 5: Commit** — `feat: threads and comments in model and core`

---

### Task 2: Undo refuses deleting a branch that has threads

**Files:**
- Modify: `src/saikei/history.py` (errors near `HistoryMismatchError`; check in `run` before writing)
- Modify: `src/saikei/cli.py` (`_step`), `src/saikei/web.py` (`stepped`)
- Test: `tests/test_history.py`, `tests/test_cli.py`, `tests/test_web.py`

**Interfaces:**
- Produces: `history.StepRefusedError(Exception)` base; `HistoryMismatchError` now subclasses it; new `history.BranchHasThreadsError(StepRefusedError)` with `__init__(self, step: Step, branch_id: int)`, message `f"cannot {step.direction.value} “{step.label}”: branch #{branch_id} has comments"`. CLI and web catch `StepRefusedError` where they caught `HistoryMismatchError`.

In `run`: after the mismatch check, for each row with `table == "branch"` whose target image is `None` (row would be deleted), raise `BranchHasThreadsError` if a `thread` row has that `branch_id`. Nothing changes.

- [ ] **Step 1: Write failing tests**:
  - `tests/test_history.py` `TestUndoRedo.test_undo_create_of_branch_with_threads_refused`: create branch, `core.start_thread` on it, `core.undo` → `BranchHasThreadsError`; branch still exists; entry not undone.
  - `test_undo_create_of_branch_without_threads_still_works` (guard against over-blocking: create two branches, thread on the first, undo second's creation succeeds).
  - `tests/test_cli.py`: `bonsai undo` in that state → exit 1, output contains `has comments`.
  - `tests/test_web.py`: `POST /undo` in that state → 422 with the message.
- [ ] **Step 2: Run, verify fail.**
- [ ] **Step 3: Implement** per Interfaces.
- [ ] **Step 4: Run, verify pass**; full suite.
- [ ] **Step 5: Commit** — `feat: undo keeps branches that have comments`

---

### Task 3: CLI `comment`, `reply`, threads in `show`

**Files:**
- Modify: `src/saikei/cli.py` (commands after `edit_details`; `_format_branch`)
- Test: `tests/test_cli.py`

**Interfaces:**
- Consumes: `core.start_thread`, `core.reply`, `BranchDetails.threads`, errors from Task 1.
- Produces:
  - `bonsai comment ID TEXT` → prints thread id (`f"{id}\n"`). Help: "Start a thread on branch ID with comment TEXT (markdown); prints the thread id."
  - `bonsai reply THREAD TEXT` → silent. Help: "Add comment TEXT to thread THREAD."
  - Errors (`BranchNotFoundError`, `BranchPrunedError`, `ThreadNotFoundError`, `EmptyCommentError`) → `click.ClickException` (exit 1).
  - `show`: after Details, only when threads exist:
    ```
    ## Threads

    ### Thread #12

    **agent** (2026-11-25 10:42): first comment

    **user** (2026-11-25 10:50): reply
    ```
    `created_at` is naive UTC: convert to local time (`.replace(tzinfo=datetime.UTC).astimezone()`), format `%Y-%m-%d %H:%M`.

- [ ] **Step 1: Write failing tests** — `class TestComment`, `TestReply`, additions to `TestShow`:
  - comment prints an id that `core.get_branch` shows; reply adds; errors exit 1 with message (missing branch, pruned, missing thread, empty text).
  - `TestShow.test_threads` (exact block above, with a frozen/known timestamp or regex on the time) and `test_omits_threads_when_none`.
- [ ] **Step 2: Run, verify fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run, verify pass**; full suite.
- [ ] **Step 5: Commit** — `feat: comment and reply commands`

---

### Task 4: Comments in the branch panel

**Files:**
- Modify: `src/saikei/templates/branch.html` (new `<section class="comments">` after Details)
- Modify: `src/saikei/web.py` (two routes next to `save_details`)
- Modify: `src/saikei/static/page.js` (Enter/Shift+Enter, grow), `src/saikei/static/page.css`
- Test: `tests/test_web.py`, `tests/test_browser.py`, snapshot in `tests/__snapshots__/test_web.ambr` (update with `--snapshot-update` and review)

**Interfaces:**
- Consumes: `core.start_thread`, `core.reply`, `BranchDetails.threads`.
- Produces:
  - `POST /branches/<id>/threads` (field `text`) and `POST /threads/<id>/comments` (field `text`): `require_shown_branch` (for the thread route: the thread's branch; missing thread → 404), then core; success re-renders `branch.html` for the branch (`hx-target="#panel"`); `EmptyCommentError` → `status_line_error(str(error))`.
  - Markup: each thread `<article class="thread" data-thread-id="N" aria-label="Thread #N">`; comments show author (`you` for user, `agent`), local time `%H:%M` with full timestamp in `title`, text through `| markdown`. Reply `<textarea class="comment-field" name="text" aria-label="Reply to thread #N" placeholder="Reply…" rows="1">` with `hx-post`, `hx-trigger="send"`, `hx-target="#panel"`. New thread textarea same class, `aria-label="New thread"`, `placeholder="New thread…"`.
  - `page.js`: keydown on `.comment-field`: Enter without Shift → `preventDefault()`; if `value.trim()` non-empty, `htmx.trigger(field, "send")`. Shift+Enter → default. Add `.comment-field` to `grow`.

- [ ] **Step 1: Write failing tests**:
  - `tests/test_web.py`: `test_start_thread_route` (author user, panel contains text), `test_reply_route`, `test_comment_route_empty_422`, `test_comment_route_missing_thread_404`, `test_comment_route_pruned_branch_404`, `test_comment_escapes_raw_html` (`<script>` rendered escaped); both routes refuse without `HX-Request` (403).
  - `tests/test_browser.py`: `test_comment_keys` (type in New thread, Shift+Enter adds newline and sends nothing; Enter sends; panel shows thread with both lines; whitespace-only + Enter sends nothing); `test_reply_goes_to_its_thread` (two threads, reply to the first, only it grows).
- [ ] **Step 2: Run, verify fail.**
- [ ] **Step 3: Implement.** Match the panel's existing section style (`h3` heading "Comments").
- [ ] **Step 4: Run, verify pass**; full suite. Look at it once via a scratch screenshot (AGENTS.md "Looking at the UI").
- [ ] **Step 5: Commit** — `feat: comments in the branch panel`

---

### Task 5: Skill docs

**Files:**
- Modify: `src/saikei/claude_plugin/skills/using-bonsai/SKILL.md`
- Test: existing plugin tests (`tests/test_plugin.py`) still pass

- [ ] **Step 1: Edit** per spec "Skill docs": concept bullet (threads hold comments by user and agent; outside undo); commands `bonsai comment ID TEXT`, `bonsai reply THREAD TEXT`; both in "free"; guidance: ask in a thread when a decision is the user's and keep working; read replies with `bonsai show`.
- [ ] **Step 2: Run** `uv run pytest tests/test_plugin.py` → PASS.
- [ ] **Step 3: Commit** — `docs: comments in the bonsai skill`
