# Agent-owned branch Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The user marks a branch owned; its session (main thread and subagents) changes, takes up and reports work on the branch's sub-tree without asking, and tokens go to the deepest doing branch of whoever spent them.

**Architecture:** A new module `src/saikei/ownership.py` owns holders, scopes, the doing path and agent claims (two new tables outside the undo history). `proposals.draft_if_needed` asks it whether a step is owned and applies owned steps after an outside-unchanged check. `spans` reads the current branch from it; `notes` reports per branch in scope. A PreToolUse hook hands the subagent's `agent_id` to the CLI.

**Tech Stack:** Python, SQLAlchemy, Alembic, click, Flask/htmx, pytest, Playwright.

**Spec:** `docs/superpowers/specs/2026-12-20-agent-owned-branch-design.md`

## Global Constraints
- Only the web UI sets or clears `branch.owned`; no CLI command.
- Holder = (session id, agent id or `None` for the main thread). Agent id comes from env `BONSAI_AGENT_ID`, session id from `CLAUDE_CODE_SESSION_ID`.
- `agent_claim`, `path_change` and `document_seen` are written with Core statements, outside the undo history (like `work_span`, `session_cursor`).
- Migration 0025 changes no `branch` rows: the undo history stays (precedent: 0020).
- Refusal text: `one doing path: set #C done or todo first`.
- Replaced-session note: `#X now belongs to the session of #P; stop work on it.`
- `bonsai show` lines: `Owned: yes`, `Owned by #P`, `Held by agent <id>`.
- No code comments (rules/general.md). Conventional Commits. Run `uv run ruff format && uv run ruff check`, `uv run pyright`, `uv run pytest` before each commit.
- Skill wording changes: micro-test first; ask the user for a budget before running `scripts/micro.py`.

## Review Focus
- Undo after owned changes: undoing a `doing` leaves `path_change` pointing at a todo branch; the current branch must fall back to the nearest doing ancestor in scope, never a todo or out-of-scope branch. Test in Task 3.
- Two live subagents claiming the same sub-tree, or one claiming inside the other's: the second is refused (`BranchClaimedError`), nothing changes. Test in Task 3.
- An owned prune of a branch whose sub-tree has a doing branch held by a live subagent: refused for the main thread (outside its scope). Test in Task 4.
- User clears `owned` while a subagent holds a sub-tree: the claim ends and the subagent's next owned change drafts. Test in Task 6.
- A subagent transcript with messages before its first claim and after its claimed branch went done: before → main thread's branch at that time; after → nearest doing ancestor recorded at that time. Test in Task 5.

---

### Task 0: Spike: PreToolUse can pass the agent id

Throwaway; nothing committed but a note in the spec.

- [ ] **Step 1:** In `tests/scratch/`, a hook script that prints `{"hookSpecificOutput": {"hookEventName": "PreToolUse", "updatedInput": {"command": "export BONSAI_AGENT_ID=<agent_id>; <command>"}}}` for Bash calls carrying `agent_id`. Register it in a scratch `.claude/settings.local.json`, run a session whose subagent runs `env | grep BONSAI`.
- [ ] **Step 2:** Check: (a) the variable arrives; (b) without `permissionDecision` the normal permission flow still runs; (c) an allow rule `Bash(bonsai:*)` still matches the rewritten command (no new prompt).
- [ ] **Step 3:** If (c) fails: stop and ask the user (fallback: PostToolUse parses the command, spec approach B). Record the result in the spec under "Subagent identity". Remove the scratch settings.

### Task 1: Schema

**Files:**
- Modify: `src/saikei/models.py`
- Create: `src/saikei/migrations/versions/0025_agent_ownership.py`
- Test: `tests/test_db.py`

**Interfaces:**
- Produces: `Branch.owned: Mapped[bool]` (server default false); `AgentClaim(session_id: str, agent_id: str, branch_id: int, started_at, ended_at: datetime | None)`, PK id, table `agent_claim`; `PathChange(id, session_id: str, agent_id: str | None, branch_id: int, at)`, table `path_change`; `DocumentSeen(session_id, branch_id, design: str, plan: str)`, PK (session_id, branch_id), table `document_seen`. `work_span` unique index becomes (`session_id`, `agent_id`, `branch_id`). `SessionCursor.design_seen/plan_seen` dropped.

- [ ] **Step 1:** Test `test_migration_0025_moves_document_seen`: a 0024 database with a cursor (`design_seen="approved"`) for a session holding #2 upgrades to a `document_seen` row (`session, 2, "approved", ""`); branch rows and `change` rows unchanged; `owned` is false everywhere.
- [ ] **Step 2:** Run `uv run pytest tests/test_db.py -k 0025`: FAIL.
- [ ] **Step 3:** Change the models, generate 0025 with the AGENTS.md command, clean it up, add the data copy (`INSERT INTO document_seen SELECT c.session_id, b.id, coalesce(design_seen,''), coalesce(plan_seen,'') FROM session_cursor c JOIN branch b ON b.session_id = c.session_id`). Docstring line: adds columns and tables, changes no branch rows.
- [ ] **Step 4:** Tests pass; existing `test_db` migration round-trip passes.
- [ ] **Step 5:** Commit `feat(db): tables for agent ownership (#155)`.

### Task 2: Notes per branch, document seen per branch

**Files:** Modify `src/saikei/notes.py`, `src/saikei/core.py` (callers of `mark_seen`); Test `tests/test_notes.py`

**Interfaces:**
- Consumes: `DocumentSeen` (Task 1).
- Produces: `notes.mark_seen(session, session_id: str, branch: Branch, document: Document) -> None` (keyed per branch); `_take(session, session_id, branch_ids: Sequence[int], *, events_only: bool, events_branch: int | None = None) -> str | None`, one sentence per branch with news, joined by a space; `await_note(engine, session_id, branch_id, ...)` waits for events of `branch_id`.

- [ ] **Step 1:** Tests: existing notes tests pass unchanged after the refactor (same text for the session's own branch); `test_note_reports_each_branch_given`: user changes title of #2 and #4 → `"Since your last turn the user changed #2: title. Run bonsai show 2. Since your last turn the user changed #4: title. Run bonsai show 4."`; `test_seen_kept_per_branch`: approving #4's design is reported once for #4 and does not touch #2's seen state.
- [ ] **Step 2:** Run: FAIL.
- [ ] **Step 3:** Read/write seen states from `document_seen`; loop `_changes`/`_decisions`/`_comments` over `branch_ids`; move the cursor once. `note()` still passes `[session's branch]` until Task 6.
- [ ] **Step 4:** Pass.
- [ ] **Step 5:** Commit `refactor(notes): report and remember per branch (#155)`.

### Task 3: Ownership module: holders, scope, doing path, agent claims

**Files:** Create `src/saikei/ownership.py`; Modify `src/saikei/core.py` (`set_status`); Test `tests/test_ownership.py`, `tests/test_core.py`

**Interfaces:**
- Consumes: Task 1 tables.
- Produces:
  - `@dataclass(frozen=True) Holder(session_id: str, agent_id: str | None = None)`
  - `owned_root(session, session_id) -> int | None`: the session's branch if `owned`.
  - `scope(session, holder) -> frozenset[int]`: main thread: subtree of `owned_root` minus subtrees of live (`ended_at IS NULL`) claims of the same session; agent: subtree of its live claim; empty otherwise. Visible branches only.
  - `current(session, holder) -> int | None`: latest `path_change` of the holder if doing and in scope, else its nearest doing ancestor in scope, else the scope root; `None` with empty scope.
  - `take_path(session, holder, branch_id) -> None`: called by `set_status` for doing. Raises `PathConflictError(current_id)` (`one doing path: set #C done or todo first`) unless `branch_id` is `current` or its descendant or ancestor. For an agent without a live claim and `branch_id` in its session's main-thread scope: inserts `agent_claim`; raises `core.BranchClaimedError` when inside another live claim. Inserts `path_change`.
  - `after_status(session, branch_id) -> None`: called by `set_status` after a done/todo; for every holder whose stored current is `branch_id` or below it, inserts a `path_change` with its new `current`, so the history holds every change except undo/redo.
  - `end_agent(session, session_id, agent_id) -> None`: sets `ended_at`.
  - `core.set_status(..., session_id=None, agent_id=None)`: when `branch_id` is in `scope(Holder(session_id, agent_id))` or (agent) in the main-thread scope, no session claim; `take_path` instead, before any change (errors change nothing). Otherwise the claim as today.
- [ ] **Step 1:** Tests in `tests/test_ownership.py` (tree: owned #2 held by session S, children #4, #5, grandchild #6 under #4):
  - `test_scope_of_main_thread` → `{2,4,5,6}`; not owned → `frozenset()`.
  - `test_doing_descendant_does_not_claim`: `set_status(4, doing, session_id=S)` → #4 doing, `#4.session_id is None`, `current == 4`.
  - `test_second_path_refused`: after #4 doing, `set_status(5, doing, session_id=S)` raises `PathConflictError` with text `one doing path: set #4 done or todo first`; #5 still todo.
  - `test_done_moves_current_up`: #6 doing then done → `current == 4`.
  - `test_undo_falls_back`: #4 doing, undo → `current == 2`.
  - `test_agent_claims_subtree`: `set_status(4, doing, session_id=S, agent_id="a")` → claim row; main scope `{2,5}`; agent scope `{4,6}`.
  - `test_second_agent_refused_inside_claim`: agent "b" doing #6 → `BranchClaimedError`.
  - `test_end_agent_returns_subtree`: after `end_agent`, main scope `{2,4,5,6}`.
- [ ] **Step 2:** FAIL.
- [ ] **Step 3:** Implement; reuse `spans._subtree`-style child map but visible-only via `core`'s row helper if importable without a cycle, else a local query on `pruned_at`.
- [ ] **Step 4:** Pass, plus existing claim tests in `tests/test_core.py`.
- [ ] **Step 5:** Commit `feat(core): doing path and agent claims in owned branches (#155)`.

### Task 4: Owned changes apply at once

**Files:** Modify `src/saikei/proposals.py`, `src/saikei/cli.py`; Test `tests/test_proposals.py`, `tests/test_cli.py`

**Interfaces:**
- Consumes: `ownership.Holder`, `ownership.scope`.
- Produces: `proposals.covers(scope: frozenset[int], step: Step, owned_root: int) -> bool` (rules from spec "Owned changes"); `proposals.draft_if_needed(engine, step, holder: Holder | None = None) -> Drafted | Applied | None`, `@dataclass Applied(output: str)`. CLI `_holder() -> Holder | None` from env; `_draft` prints `Applied.output` and returns True. `set_status` steps carry `session_id` and `agent_id` arguments.
- Outside-unchanged check (spec rules), on rows read before and after the replay inside the savepoint: outside rows' fields equal; outside ids in rank order equal; for each in-scope id present before and after, the set of outside ids ranked above equal.
- [ ] **Step 1:** Tests (proposal tree as Task 3, plus an outside branch #3 between #4 and #2 in rank):
  - `test_owned_create_applies`: holder S, `create_branch(parent 4)` → applied, no draft row, new branch under #4.
  - `test_owned_prune_takes_token`: prune #5 → applied without a proposal.
  - `test_owned_title_of_root_asks`: `edit_title(2)` → drafted.
  - `test_owned_move_across_outside_asks`: move #4 above #3 → drafted (in-scope #4 gains outside #3 below it).
  - `test_owned_sort_inside_applies`: move #5 above #4 when no outside row lies between → applied.
  - `test_owned_applies_while_pending`: a pending proposal exists; owned create applies; accepting the pending one ends "tree changed".
  - `test_other_session_asks`: holder T, same create → drafted.
  - `test_main_thread_inside_agent_claim_asks`: agent "a" holds #4; main thread prunes #6 → drafted.
  - CLI: `test_cli_owned_create_prints_id` with env `CLAUDE_CODE_SESSION_ID=S` prints the new id, no draft hint.
- [ ] **Step 2:** FAIL.
- [ ] **Step 3:** In `draft_if_needed`, before the draft logic: if `holder` and `covers(...)`, replay `[step]` with `new_tokens=True` in a savepoint, run the check, commit and return `Applied`; on a failed check fall through. Skip `_refuse_while_waiting` and the open draft for applied steps.
- [ ] **Step 4:** Pass.
- [ ] **Step 5:** Commit `feat(proposals): owned changes apply without a draft (#155)`.

### Task 5: Tokens follow the current branch

**Files:** Modify `src/saikei/spans.py`, `src/saikei/core.py` (`record_agent` ends the claim), `src/saikei/cli.py` (subagent-stop); Test `tests/test_core.py` or existing spans tests

**Interfaces:**
- Consumes: `ownership.current`, `ownership.end_agent`, `PathChange`.
- Produces: `spans._target(session, session_id)` = `ownership.current(Holder(session_id))` or the claimed branch; `spans.record_agent` writes one zero-duration span per branch; `core.record_agent` calls `ownership.end_agent` after recording.
- [ ] **Step 1:** Tests:
  - `test_turn_splits_on_path_change`: S's turn on #2; doing #4 mid-turn → spans `[#2, #4]` (via `follow_claims`).
  - `test_agent_tokens_split_by_path`: agent transcript with messages at t1 (before claim), t2 (after claiming #4), t3 (after doing #6), t4 (after #6 done) → tokens on #2 (main's branch at t1), #4, #6, #4.
  - `test_agent_stop_ends_claim`: after `record_agent`, `agent_claim.ended_at` set.
  - `test_rerecord_replaces_agent_spans`: recording twice leaves one row per branch.
- [ ] **Step 2:** FAIL.
- [ ] **Step 3:** Branch at time t for an agent: its latest `path_change` with `at <= t`; none → main thread's turn span at t (existing lookup). Undo/redo write no `path_change`: messages after an undo stay on the branch recorded before it.
- [ ] **Step 4:** Pass; full `tests/test_core.py`.
- [ ] **Step 5:** Commit `feat(spans): credit tokens to the deepest doing branch (#155)`.

### Task 6: Marking owned (web), replaced sessions, notes for descendants, show lines

**Files:** Modify `src/saikei/core.py`, `src/saikei/web.py`, `src/saikei/templates/branch.html`, tree template/CSS for the badge, `src/saikei/notes.py`, `src/saikei/cli.py` (`show`, `await-branch`); Test `tests/test_core.py`, `tests/test_web.py`, `tests/test_notes.py`, `tests/test_cli.py`, `tests/test_browser.py`

**Interfaces:**
- Produces: `core.set_owned(engine, branch_id: int, owned: bool) -> None` (tracked write, label `owned #ID` / `not owned #ID`): sets the flag; on `True` clears `session_id` of every descendant; on `False` ends live agent claims in the subtree. Route `POST /branches/<id>/owned` (form `owned=true|false`), returns the panel.
- `notes.note`: branches = `scope` of the main thread when owned, else the session's branch; a session with no branch whose link a user change cleared gets `#X now belongs to the session of #P; stop work on it.` once.
- `await_note`: accepts `branch_id` in the main-thread scope; else `NotSessionBranchError`.
- `cli show`: the three lines.
- [ ] **Step 1:** Tests:
  - `test_set_owned_replaces_descendant_sessions`: #4 linked to T; mark #2 owned → `#4.session_id is None`; T's next note equals `#4 now belongs to the session of #2; stop work on it.`; undo restores the link.
  - `test_clear_owned_ends_claims`.
  - `test_note_reports_grandchild_change`: user retitles #6 → note names #6.
  - `test_await_descendant`: await #4 returns on approval of #4's design.
  - web: `test_owned_toggle` posts and sees the flag; browser: toggle visible in panel, badge on the tree node after click (use `expect`).
  - cli: `test_show_owned_lines`.
- [ ] **Step 2:** FAIL.
- [ ] **Step 3:** Implement; toggle next to the estimate trigger, styled like it; badge follows the doing marker style.
- [ ] **Step 4:** Pass; full `uv run pytest`.
- [ ] **Step 5:** Commit `feat(web): mark a branch agent-owned (#155)`.

### Task 7: PreToolUse hook passes the agent id

**Files:** Modify `src/saikei/cli.py` (`hook pre-tool`, `_holder`), `src/saikei/claude_plugin/hooks/hooks.json`; Test `tests/test_cli.py`, `tests/test_plugin.py`

**Interfaces:**
- Consumes: Task 0 result.
- Produces: `bonsai hook pre-tool`: input with `agent_id`, `tool_name == "Bash"`, and `bonsai` as a word in `tool_input.command` → prints the `updatedInput` JSON from Task 0 (other `tool_input` keys kept); else prints nothing.
- [ ] **Step 1:** Tests: `test_pre_tool_prefixes_agent_id`, `test_pre_tool_ignores_main_thread`, `test_pre_tool_ignores_other_commands`, `test_hooks_json_has_pre_tool`.
- [ ] **Step 2:** FAIL. **Step 3:** Implement. **Step 4:** Pass.
- [ ] **Step 5:** Commit `feat(plugin): tell bonsai which subagent calls it (#155)`.

### Task 8: Skill wording

**Files:** Modify `src/saikei/claude_plugin/skills/using-bonsai/SKILL.md`; Create `evals/micro/owned-branch-*.yaml`

- [ ] **Step 1:** Ask the user for a micro-test budget.
- [ ] **Step 2:** Micro-test the line(s): owned branch changes apply at once; one doing path per holder; a subagent takes a sub-branch with `bonsai status N doing`. Without-arm clean → no wording change. 1–2 phrasings, pick fewest matches/words; read every match.
- [ ] **Step 3:** Commit `docs(skills): owned branches (#155)`; run the bench tag before merging.

### Task 9: Finish
- [ ] Full checks; merge `feat/agent-owned-branch` into `main` with `--no-ff` after the user agrees; bump version in `pyproject.toml` if releasing.
