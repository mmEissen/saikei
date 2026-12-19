# Design and Plan Approval Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A branch links its design doc and plan; the user approves each in the branch panel (the plan with a build mode), and the agent learns of the decision whether it waits, works, or is idle.

**Architecture:** Five nullable columns on `branch` hold the two documents. Agent attaches go through `proposals` like other agent edits (no OK needed); user decisions are user writes, so the undo history records them and `notes` reports them. `bonsai await-branch` waits on the session's `notes` cursor; a synchronous PostToolUse hook delivers the same note mid-turn.

**Tech Stack:** Python, SQLAlchemy + Alembic (SQLite), click, Flask + htmx + Jinja, pytest + Playwright.

**Spec:** `docs/superpowers/specs/2026-12-19-design-plan-approval-design.md`

## Global Constraints

- Document states: `waiting`, `approved`, `changes`. Build modes: `inline`, `subagents`.
- Note texts, verbatim: `design approved`, `design: changes requested`, `plan approved: inline`, `plan approved: subagents`, `plan: changes requested`.
- UI labels, verbatim: `Design`, `Plan`, `Approve`, `Request changes`, `Build inline`, `Build with subagents`; approved state shows `approved` (plan: `approved · inline` / `approved · subagents`).
- No code comments (rules/general.md). Conventional Commits. Run `uv run ruff format && uv run ruff check`, `uv run pyright`, `uv run pytest` before each commit.
- Wording changes in `src/saikei/claude_plugin/` need micro-tests first (AGENTS.md); ask the user for a budget before running them.

## Review Focus

- Undo of an approval: the panel goes back to `waiting` and the buttons return (history restores the row). Test in Task 1.
- An entry recorded before the migration has no document keys: `notes` must not raise `KeyError`. Test in Task 3.
- Approving twice (two tabs): the second click is refused with a status line, not a 500. Test in Task 4.
- `await-branch` killed (SIGTERM from Claude Code): the dot goes away. Test in Task 3.
- An attach path outside the repo or missing (`../x.md`, `/etc/passwd`, typo): refused, nothing stored. Test in Task 2.

---

### Task 1: Document columns and core rules

**Files:**
- Modify: `src/saikei/models.py`, `src/saikei/core.py`
- Create: `src/saikei/migrations/versions/0022_branch_documents.py` (generate per AGENTS.md, `rev_id="0022"`, message `branch documents`; no row changes, so `change` stays)
- Test: `tests/test_core.py`, `tests/test_models.py` if it checks columns

**Interfaces:**
- Produces:
  - `models.Document(enum.StrEnum)`: `DESIGN = "design"`, `PLAN = "plan"`
  - `models.DocumentState(enum.StrEnum)`: `WAITING`, `APPROVED`, `CHANGES` (values lowercase)
  - `models.BuildMode(enum.StrEnum)`: `INLINE`, `SUBAGENTS`
  - `Branch.design_path: str | None`, `Branch.design_state: DocumentState | None`, `Branch.plan_path: str | None`, `Branch.plan_state: DocumentState | None`, `Branch.plan_build: BuildMode | None`
  - `core.DocumentView(path: str, state: models.DocumentState, build: models.BuildMode | None)` (frozen dataclass); `BranchDetails.design: DocumentView | None = None`, `BranchDetails.plan: DocumentView | None = None`
  - `core.attach_document(engine, branch_id: int, document: str, path: str) -> None` (`document` is the `Document` value, so the proposal step stays JSON)
  - `core.approve_document(engine, branch_id: int, document: models.Document, build: models.BuildMode | None = None) -> None`
  - `core.request_changes(engine, branch_id: int, document: models.Document, reason: str) -> int` (the new thread's id)
  - Errors: `core.DesignNotApprovedError(branch_id)`, `core.DocumentNotWaitingError(branch_id, document)`, `core.BuildModeError` (plan approved without build, or design with build)

- [ ] **Step 1: Write the failing tests** (class `TestDocuments` in `tests/test_core.py`, `database` fixture; agent engine attaches, user engine decides)

```python
def test_attach_sets_waiting(agent): core.attach_document(agent, 2, "design", "d.md")
    -> get_branch(agent, 2).design == DocumentView("d.md", WAITING, None)
def test_attach_again_after_changes_sets_waiting
def test_plan_refused_while_design_not_approved -> raises DesignNotApprovedError, plan stays None
def test_plan_allowed_without_design
def test_attach_plan_clears_build  # re-attach after approval: state WAITING, build None
def test_approve_design -> design.state == APPROVED, build None
def test_approve_plan_needs_build -> BuildModeError; with SUBAGENTS -> APPROVED, SUBAGENTS
def test_approve_design_with_build_refused -> BuildModeError
def test_approve_not_waiting_refused -> DocumentNotWaitingError (none attached, and already approved)
def test_request_changes_starts_user_thread -> state CHANGES; thread's one comment is the reason, author USER
def test_request_changes_empty_reason_refused -> EmptyCommentError, state stays WAITING
def test_undo_approval_restores_waiting  # history.undo -> WAITING (Review Focus)
def test_pruned_branch_refused -> BranchPrunedError for all three
```

- [ ] **Step 2: Run** `uv run pytest tests/test_core.py -k Documents -n0` — Expected: FAIL (`attach_document` undefined).
- [ ] **Step 3: Add enums and columns in `models.py`, generate and clean migration 0022.**
- [ ] **Step 4: Implement the three functions in `core.py`** next to `edit_details`, each in `db.write_session(engine, f"{document} #{branch_id}")` with `_editable_branch`. `request_changes` sets the state and adds the thread and comment in the same session (`models.Thread` + `_add_comment`, as `start_thread`), after `_require_comment(reason)`. Fill `BranchDetails.design`/`plan` where `get_branch` builds it.
- [ ] **Step 5: Run** the tests and `uv run pytest tests/test_db.py tests/test_history.py` — Expected: PASS.
- [ ] **Step 6: Commit** `feat(core): design and plan documents on branches (#153)`

### Task 2: `bonsai design` / `bonsai plan` and `bonsai show`

**Files:**
- Modify: `src/saikei/proposals.py`, `src/saikei/cli.py`
- Test: `tests/test_cli.py`, `tests/test_proposals.py`

**Interfaces:**
- Consumes: `core.attach_document`, `BranchDetails.design/plan`
- Produces: operation `"attach_document"` in `proposals.OPERATIONS` (summary `Attach design of #ID: PATH` / `Attach plan of #ID: PATH`), not in `_ASK_FIRST`; CLI `bonsai design ID PATH`, `bonsai plan ID PATH`; `bonsai show` lines `Design: PATH (STATE)` and `Plan: PATH (approved · subagents)` after `Estimate:`, only when attached.

- [ ] **Step 1: Write the failing tests**

```python
def test_design_attaches(cli in project, file docs/d.md exists): `bonsai design 2 docs/d.md` exit 0
    -> core.get_branch(...).design.path == "docs/d.md"
def test_path_relative_to_cwd_stored_relative_to_root  # run from docs/: `design 2 d.md` stores "docs/d.md"
def test_missing_or_outside_path_refused  # "nope.md", "../x.md", "/etc/passwd": exit 1, design None (Review Focus)
def test_plan_before_design_approved_refused -> exit 1, message from DesignNotApprovedError
def test_attach_joins_open_draft  # with a draft open: stderr "Added to draft proposal", design None
def test_show_lists_documents -> "Design: docs/d.md (waiting)" in output
```

- [ ] **Step 2: Run** `uv run pytest tests/test_cli.py -k "design or plan or show_lists" -n0` — Expected: FAIL.
- [ ] **Step 3: Implement.** One click helper builds both commands. Path: resolve against cwd; refuse unless it is a file inside the project root (`db.find_database(cwd).parent.parent`); store it relative to the root, POSIX form. Then `_draft(engine, "attach_document", branch_id=..., document=..., path=...)` else `core.attach_document`. Map core errors to `click.ClickException`.
- [ ] **Step 4: Run** tests — Expected: PASS.
- [ ] **Step 5: Commit** `feat(cli): attach design and plan to a branch (#153)`

### Task 3: Notes, `bonsai await-branch`, waiting dot

**Files:**
- Modify: `src/saikei/notes.py`, `src/saikei/models.py` (`SessionCursor.awaiting_pid: int | None`), `src/saikei/core.py` (`layout_nodes`), `src/saikei/cli.py`
- Create: `src/saikei/migrations/versions/0023_cursor_awaiting.py`
- Test: `tests/test_notes.py`, `tests/test_cli.py`, `tests/test_core.py`

**Interfaces:**
- Consumes: Task 1 columns.
- Produces:
  - `notes.note` reports user decisions on the branch's own row with the Global Constraints texts, after the field names and before comments, e.g. `Since your last turn the user changed #2: plan approved: subagents. Run bonsai show 2.` The document columns are not in `FIELDS`.
  - `notes.await_note(engine, session_id: str, branch_id: int, *, poll_seconds: float = 0.5) -> str`: returns at once if a decision or user comment is pending past the cursor, else waits (same `data_version` loop as `core.await_reply`); returns the `note` line and moves the cursor. Holds `os.getpid()` in the cursor's `awaiting_pid` while waiting, cleared in `finally` only if still its own (Core statements, never ORM). Raises `notes.NotSessionBranchError(branch_id)` when `branch_id` is not the session's branch.
  - CLI `bonsai await-branch ID`: needs `CLAUDE_CODE_SESSION_ID` (else ClickException `bonsai await-branch runs inside a Claude Code session`); SIGTERM handled like `bonsai await`.
  - `layout_nodes`: `awaiting` also true for a branch with a `waiting` document, or whose session's cursor has a live `awaiting_pid`.
  - Branch-level `awaiting_pid` stays off `branch`: undo restores whole branch rows and would bring back stale pids.

- [ ] **Step 1: Write the failing tests**

```python
# test_notes.py, existing fixtures agent/user/linked
def test_design_approved -> note == _line("design approved")
def test_plan_approved_with_build -> _line("plan approved: subagents")
def test_changes_requested_with_thread -> _line("design: changes requested; new comment in thread N")
def test_agent_attach_not_reported -> None
def test_entry_without_document_keys  # Change row whose images lack design_state: no KeyError (Review Focus)
def test_await_returns_pending_at_once
def test_await_wakes_on_approval  # thread approves after 0.2 s; returns the line
def test_await_ignores_detail_edits_until_event  # details edit alone does not return; then approval returns line with both
def test_await_other_branch_refused -> NotSessionBranchError
def test_await_clears_pid_on_exit  # also on KeyboardInterrupt/SystemExit (Review Focus)
# test_core.py
def test_waiting_document_marks_awaiting / def test_live_cursor_pid_marks_awaiting
```

- [ ] **Step 2: Run** `uv run pytest tests/test_notes.py -n0` — Expected: FAIL.
- [ ] **Step 3: Implement** in `notes.py`: split `note` into branch lookup plus `_note(session, session_id, branch_id)`; add `_decisions(before, after)` reading images with `.get`. Add migration 0023 and the CLI command next to `await_`.
- [ ] **Step 4: Run** all three test files — Expected: PASS.
- [ ] **Step 5: Commit** `feat(notes): report approvals and wait for them with await-branch (#153)`

### Task 4: Branch panel rows and buttons

**Files:**
- Modify: `src/saikei/web.py`, `src/saikei/templates/branch.html`, `src/saikei/static/page.css` if needed
- Test: `tests/test_web.py`, `tests/test_browser.py`

**Interfaces:**
- Consumes: `core.approve_document`, `core.request_changes`, `BranchDetails.design/plan`
- Produces: `POST /branches/<id>/documents/<document>/approve` (form `build` for plan), `POST /branches/<id>/documents/<document>/changes` (form `reason`); both return `branch_panel(id)`; core errors → `status_line_error(str(error))`.

- [ ] **Step 1: Write the failing tests**

```python
# test_web.py
def test_approve_design -> 200, state APPROVED
def test_approve_plan_build_subagents -> plan.build == SUBAGENTS
def test_approve_twice_shows_error -> second POST shows the DocumentNotWaitingError text, not 500 (Review Focus)
def test_changes_needs_reason -> empty reason: status line error, still WAITING
def test_locked_panel_has_no_buttons  # while a proposal waits
# test_browser.py (live_url)
def test_design_row_approve  # attach via core; open #branch-2; click "Approve"; expect row text "approved"
def test_plan_row_build_with_subagents -> expect "approved · subagents"
def test_request_changes_adds_thread -> fill reason, send; expect thread with the reason; tree shows no dot for #2 afterwards
def test_document_link_posts_open  # link has hx-post="/open" with the path
```

- [ ] **Step 2: Run** `uv run pytest tests/test_web.py tests/test_browser.py -k "approve or changes or document" -n0` — Expected: FAIL.
- [ ] **Step 3: Implement.** Rows under Goal, one per attached document, labels from Global Constraints. The path link uses the same `hx-post="/open"` attributes `markdown._rewrite_link` sets (render it through `markdown.render(f"[{path}]({path})")` or a shared macro; pick one, no duplicated attribute set). Request changes: a `<details>` with a textarea and a send button.
- [ ] **Step 4: Run** tests; then stress the new browser tests per AGENTS.md ("Browser tests that do not flake").
- [ ] **Step 5: Commit** `feat(web): approve design and plan in the branch panel (#153)`

### Task 5: Mid-turn hook

**Files:**
- Modify: `src/saikei/cli.py`, `src/saikei/claude_plugin/hooks/hooks.json`
- Test: `tests/test_cli.py`, `tests/test_plugin.py` if it checks hooks.json

**Interfaces:**
- Produces: `bonsai hook tool-done` (synchronous PostToolUse): `_run_hook` with `_context("PostToolUse", notes.note(engine, session_id))`. A second PostToolUse entry in hooks.json, no `async`, same `command -v bonsai … || true` guard. The async `progress` entry stays.

- [ ] **Step 1: Write the failing test** `test_hook_tool_done_reports_approval`: linked session, user approves, run hook with payload `{"session_id": "s1"}` → stdout JSON `hookSpecificOutput.hookEventName == "PostToolUse"` and `additionalContext == "Since your last turn the user changed #2: design approved. Run bonsai show 2."`; second run prints nothing.
- [ ] **Step 2: Run** — Expected: FAIL. **Step 3: Implement.** **Step 4: Run** — Expected: PASS; time one hook run (`time bonsai hook tool-done < payload`) and report the number.
- [ ] **Step 5: Commit** `feat(plugin): tell the agent about approvals mid-turn (#153)`

### Task 6: Skill wording and release

**Files:**
- Modify: `src/saikei/claude_plugin/skills/start-branch/SKILL.md`, `src/saikei/claude_plugin/skills/using-bonsai/SKILL.md`, `pyproject.toml` (version bump)
- Create: `evals/micro/<case>.yaml` per changed line (see `evals/README.md`, "Wording micro-tests")

- [ ] **Step 1: Ask the user for a micro-test budget.**
- [ ] **Step 2: Draft the lines.** start-branch, between brainstorm and build: after you write the design doc, run `bonsai design ID PATH`, then `bonsai await-branch ID` in the background; on `changes requested`, read the thread, revise, attach again; the same for the plan with `bonsai plan ID PATH`; build inline or with subagents as approved. The user approves in the web UI, not in the chat. using-bonsai: list `design`, `plan`, `await-branch`.
- [ ] **Step 3: Micro-test** each line (1–2 phrasings, read every match), pick per AGENTS.md, then the bench tag.
- [ ] **Step 4: Bump** the version in `pyproject.toml`; run the full suite, ruff, pyright.
- [ ] **Step 5: Commit** `feat(plugin): start-branch waits for design and plan approval (#153)`
