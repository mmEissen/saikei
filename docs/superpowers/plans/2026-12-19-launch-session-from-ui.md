# Launch Session from UI Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One "Open session" button per branch that starts (headless, then in VS Code) or reopens the branch's Claude session, and a hook line that tells the session what the user changed on its branch.

**Architecture:** `core.link_session` links a branch to a session id as one undo step. The web route runs `claude -p --session-id UUID PROMPT` (no tools), links, and sends the browser to `vscode://…`. A new module `notes` keeps a per-session cursor (`session_cursor`, outside the undo history) over `change` and `comment` ids and builds the "Since your last turn…" line; the prompt-submit and session-start (resume) hooks print it.

**Tech Stack:** Python, SQLAlchemy, Alembic, Flask + htmx, click, pytest, Playwright.

**Spec:** `docs/superpowers/specs/2026-12-19-launch-session-from-ui-design.md`

## Global Constraints

- Headless prompt, exact: `You work on branch #{id}. Use no tools now. When the user writes next, start with /bonsai:next-task {id}. Reply only: Ready for #{id}.`
- First open URL: `vscode://anthropic.claude-code/open?session={uuid}&prompt=go`; later opens: `vscode://anthropic.claude-code/open?session={session_id}` (no prompt).
- Headless timeout: 60 s.
- Undo label of the link: `start session for #{id}`; actor user (web engine).
- Note line, exact shape: `Since your last turn the user changed #{id}: {parts}. Run bonsai show {id}.` Parts joined by `; `, in this order: changed fields (`title, goal, details, estimate, status`, in that order, comma-separated), `new comment in thread {t}` (one per thread, ascending), `child #{c} added` / `child #{c} pruned` / `child #{c} now {status}` (ascending child id).
- Reported: only `actor = user`, `undone = false` change entries, and comments with `author = user`. Not rank moves, not `session_id` changes, not agent changes.
- Button hidden: done branch without session, proposed view, compost.
- No code comments (user rule). Migration changes no rows.

## Review Focus

- Double click on "Open session" before the first run returns: second run's link finds the branch linked → opens the existing session, no error (Task 3 test `test_second_start_opens_existing`).
- `claude` missing / non-zero exit / timeout: status line error, branch stays unlinked (Task 3 tests).
- Session linked before this release (no cursor row): first hook call reports nothing and creates the row (Task 2 test `test_no_cursor_starts_silent`).
- User undoes their own change after the cursor: entry is `undone`, not reported (Task 2 test `test_undone_change_not_reported`).
- Hook in a session that holds no branch, or outside a project: no output, never fails (Task 4 tests).

---

### Task 1: Link a branch to a session

**Files:**
- Modify: `src/saikei/core.py`
- Test: `tests/test_core.py`

**Interfaces:**
- Produces: `core.link_session(engine: sqlalchemy.Engine, branch_id: int, session_id: str) -> str` — returns the branch's session id after the call: `session_id` if it linked, the existing one if the branch already had a session (then nothing is written). Raises `BranchNotFoundError`, `BranchPrunedError`. Tracked write labelled `start session for #{branch_id}`. Status unchanged.

- [ ] **Step 1: Write failing tests** in a new class `TestLinkSession`:
  - `test_links_todo_branch`: `link_session(e, 2, "s1") == "s1"`; `get_branch(e, 2).session_id == "s1"`; status still todo.
  - `test_keeps_existing_session`: link `s1`, then `link_session(e, 2, "s2") == "s1"`; session id still `s1`.
  - `test_undo_unlinks`: link, `undo`; session id is `None`.
  - `test_pruned_refused`: prune #4, `link_session(e, 4, "s1")` raises `BranchPrunedError`.
  - `test_doing_by_linked_session_keeps_link`: link `s1` to #2, `set_status(e, 2, DOING, session_id="s1")` succeeds; session id `s1`.
- [ ] **Step 2:** `uv run pytest tests/test_core.py -k LinkSession` → FAIL (no `link_session`).
- [ ] **Step 3:** Implement in `core.py` next to `set_status`, with `db.write_session` and `_editable_branch`.
- [ ] **Step 4:** Tests pass.
- [ ] **Step 5:** Commit `feat(core): link a branch to a session`.

### Task 2: Session cursor and the change note

**Files:**
- Create: `src/saikei/notes.py`
- Modify: `src/saikei/models.py`, `src/saikei/core.py` (call `start_cursor` where a claim/link is written)
- Create: `src/saikei/migrations/versions/0021_session_cursor.py` (command in AGENTS.md, `rev_id="0021"`, message `session cursor`)
- Modify: `tests/test_db.py` (head revision 0021)
- Test: `tests/test_notes.py`

**Interfaces:**
- Consumes: `core.link_session` (Task 1).
- Produces:
  - `models.SessionCursor`: table `session_cursor`, `session_id: str` PK, `change_id: int`, `comment_id: int`. Written only by `notes` with Core statements (like `spans`), never tracked.
  - `notes.start_cursor(session: sqlalchemy.orm.Session, session_id: str) -> None`: insert-or-ignore at current `max(change.id)` / `max(comment.id)` (0 when empty). Called in `link_session` and in `set_status` where it sets `branch.session_id`.
  - `notes.note(engine: sqlalchemy.Engine, session_id: str) -> str | None`: in one `db.locked_session`: the branch whose `session_id` matches (none → `None`); no cursor → `start_cursor`, return `None`; else build the line from entries/comments after the cursor, move the cursor to the current max ids, commit, return the line or `None` when nothing matched.

Matching per Global Constraints. Branch fields come from `change.rows` with `table == "branch"`: row key `id == B` → fields among title/goal/details/estimate/status whose before ≠ after; row with `parent_id` (before or after) `== B` and key ≠ B → `before is None` → added; `pruned_at` None → set → pruned; `status` changed → `now {after status}`. Several entries touching the same thing report it once.

- [ ] **Step 1: Write failing tests** (`tests/test_notes.py`, user engine = `db.open_database(path, actor=USER)`, agent engine default; branch #2 linked to `s1`):
  - `test_no_branch_no_note`: `note(e, "other") is None`.
  - `test_nothing_new`: link, `note(e, "s1") is None`.
  - `test_user_field_changes`: user sets goal and details of #2 → `note == "Since your last turn the user changed #2: goal, details. Run bonsai show 2."`; second `note` → `None`.
  - `test_agent_change_not_reported`: agent edits goal of #2 → `None`.
  - `test_rank_move_not_reported`: user moves #3 above #2 → `None`.
  - `test_user_comment`: user starts thread T on #2 → `"…#2: new comment in thread T. Run…"`; agent reply → `None`.
  - `test_children`: user adds child #5 under #2, then marks #5 done → `"…#2: child #5 added; child #5 now done. Run…"`; separately prune a child → `child #N pruned`.
  - `test_undone_change_not_reported`: user edits title, user undoes → `None`.
  - `test_no_cursor_starts_silent`: set `branch.session_id` directly via the CLI path (`set_status` with session id), delete the cursor row, user edits goal, `note` → `None`; next user edit → reported.
  - `test_claim_starts_cursor`: `set_status(e, 2, DOING, session_id="s1")`, then user edits title → reported.
- [ ] **Step 2:** `uv run pytest tests/test_notes.py` → FAIL (no module).
- [ ] **Step 3:** Model, migration (review generated file), `notes.py`, `start_cursor` calls in `core`. Bump `tests/test_db.py` head to `0021`.
- [ ] **Step 4:** `uv run pytest tests/test_notes.py tests/test_db.py tests/test_core.py` → PASS.
- [ ] **Step 5:** Commit `feat(notes): tell a session what the user changed on its branch`.

### Task 3: Start or open the session from the branch panel

**Files:**
- Modify: `src/saikei/web.py`, `src/saikei/templates/branch.html`, `src/saikei/static/page.css` (button only if needed)
- Test: `tests/test_web.py`, `tests/test_browser.py`

**Interfaces:**
- Consumes: `core.link_session` (Task 1).
- Produces: `POST /branches/<id>/session`. Branch has session → `HX-Redirect: vscode://anthropic.claude-code/open?session={sid}`, no process. No session → `shutil.which("claude")` (missing → 422 status line `` Claude Code `claude` command not found ``), `uuid.uuid4()`, `subprocess.run([claude, "-p", "--session-id", uuid, PROMPT], cwd=project_root, capture_output=True, text=True, timeout=60, check=False)`; non-zero → 422 with stderr (or `` `claude` failed (N) ``); `TimeoutExpired` → 422 `` `claude` did not answer in 60 s ``; success → `link_session`; returned id ≠ uuid → redirect without `&prompt=go`, else with it. Errors render `save_status.html` like `/open`.
- Template: the button shows when `not proposed and not locked and (branch.session_id or branch.status.value != 'done')`; `hx-post` the route, `hx-disabled-elt="this"`, label "Open session", "Starting session…" while the request runs (htmx request class). Compost does not render `branch.html` with the button (check).

- [ ] **Step 1: Write failing web tests** (class `TestSession`, extend `_FakeCode` or add a `_FakeClaude` with the same shape that records args and `cwd`, optional `raises=subprocess.TimeoutExpired`):
  - `test_starts_and_links`: POST → 200, `HX-Redirect` equals `vscode://anthropic.claude-code/open?session={U}&prompt=go` where `U` is the `--session-id` arg; args `[…, "-p", "--session-id", U, "You work on branch #2. Use no tools now. When the user writes next, start with /bonsai:next-task 2. Reply only: Ready for #2."]`; `timeout == 60`; branch #2 `session_id == U`.
  - `test_reopens_without_run`: link `s1` first → redirect `…?session=s1`, no call.
  - `test_second_start_opens_existing`: fake run links `s9` to #2 during the call (side effect) → redirect `…?session=s9`, no `prompt`.
  - `test_claude_missing`, `test_claude_fails`, `test_claude_timeout`: 422, message as above, `session_id is None`.
  - `test_button_hidden_on_done_without_session` / `test_button_shown_on_done_with_session` / `test_button_hidden_in_proposed_view`: check `hx-post="/branches/N/session"` in the panel.
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement route and template.
- [ ] **Step 4:** Web tests pass.
- [ ] **Step 5: Browser test** `test_open_session_button`: monkeypatch the runner in the live server to link `s1` without a process; intercept navigation to `vscode://` (`page.route` cannot catch custom schemes: listen with `page.on("request")` or check `window.location` via a stub `page.add_init_script` that records `location.href` assignments; use what works with htmx's `HX-Redirect`, which sets `window.location.href`). Assert the recorded URL equals `vscode://anthropic.claude-code/open?session=s1&prompt=go` and the button is enabled again. Follow AGENTS.md "Browser tests that do not flake".
- [ ] **Step 6:** `uv run pytest tests/test_web.py tests/test_browser.py -k "session or Session"` → PASS.
- [ ] **Step 7:** Commit `feat(web): open session button starts or reopens the branch's session`.

### Task 4: Hooks deliver the note

**Files:**
- Modify: `src/saikei/cli.py`, `src/saikei/plugin.py`, `src/saikei/claude_plugin/hooks/hooks.json`
- Test: `tests/test_cli.py`, `tests/test_plugin.py`

**Interfaces:**
- Consumes: `notes.note` (Task 2).
- Produces:
  - `_run_hook`'s `record` returns `str | None`; non-`None` is echoed.
  - `prompt-submit`: `start_turn`, then `note`; line → `{"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": LINE}}`.
  - `session-start`: reads the stdin payload. `source == "resume"` → only the note as `{"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": LINE}}`, nothing without a line. Other sources → today's output unchanged (stdin may be empty: still today's output).
  - `hooks.json` SessionStart matcher `startup|clear|compact|resume`.

- [ ] **Step 1: Write failing tests**: prompt-submit with a pending user change prints the JSON above with the exact line; without changes prints nothing; session without branch prints nothing; session-start `resume` prints only the note JSON; `resume` without changes prints nothing; `startup` unchanged (existing snapshot); bad stdin → no output, exit 0. `tests/test_plugin.py`: matcher contains `resume`.
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Tests pass.
- [ ] **Step 5:** Commit `feat(hooks): deliver the change note on prompt and resume`.

### Task 5: Finish

- [ ] `uv run ruff format && uv run ruff check && uv run pyright && uv run pytest` → all clean.
- [ ] Manual check with the user: click "Open session" on a todo branch in the real UI; VS Code shows "Ready for #N" and "go"; send it; edit the branch's details in the UI; next prompt in that session gets the note.
- [ ] Bump the version in `pyproject.toml` (release), commit `chore: release X.Y.Z`.
- [ ] Merge `feat/launch-session` into `main` with `--no-ff` after the user's OK.
