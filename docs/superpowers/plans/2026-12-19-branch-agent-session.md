# Branch knows its agent session Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A branch records the one Claude Code session that claimed it; that session works only that branch, and its time goes there.

**Architecture:** New nullable unique column `branch.session_id`, set by `core.set_status` when a session sets a branch doing (inside the recorded write, so undo/redo carry it). The CLI passes `CLAUDE_CODE_SESSION_ID`. `spans` credits a session's turns to its claimed branch instead of the focus. The next-task skill tells the agent its session ends after split or done.

**Tech Stack:** Python, SQLAlchemy, Alembic, click, pytest.

**Spec:** `docs/superpowers/specs/2026-12-19-branch-agent-session-design.md`

## Global Constraints

- Session id comes only from env `CLAUDE_CODE_SESSION_ID`; unset or empty → nothing linked, nothing refused.
- Only the branch named in `status ID doing` is claimed, never promoted ancestors.
- A branch keeps its session after done; nothing ever clears it except undo of the claiming write.
- Commands: `uv run pytest`, `uv run ruff format && uv run ruff check`, `uv run pyright`.
- No code comments of our own (docstrings in existing style are fine; migration comment line like 0015 is fine).

## Review Focus

1. Session claims mid-turn: its open span sits on the old focus; after the claim the rest of the turn must go to the claimed branch (Task 3, `test_claim_moves_open_span`).
2. Undo of the claiming `doing` removes the claim, so the session can claim again (Task 1, `test_undo_removes_claim`).
3. Drafted status (a draft is open): the session id travels in the step and the refusal fires at draft time (Task 2, `test_drafted_status_carries_session`).
4. Same session sets its own done branch doing again (reopen): allowed, no error (Task 1, `test_reopen_own_branch`).
5. Another session's focus change must not move a claimed session's span (Task 3, `test_focus_change_leaves_claimed_session`).

---

### Task 1: Claim in the model and `set_status`

**Files:**
- Modify: `src/saikei/models.py` (`Branch`)
- Create: `src/saikei/migrations/versions/0020_branch_session.py` (autogenerate per AGENTS.md, rev_id `0020`, message `branch session`)
- Modify: `src/saikei/core.py` (`set_status`, new errors, `BranchDetails`, `branch_details`)
- Test: `tests/test_core.py` (new `class TestSessionClaim`, uses `tree_engine` and `_set_status`-style confirmation helper)

**Interfaces:**
- Produces:
  - `models.Branch.session_id: Mapped[str | None]`, unique (`sqlalchemy.Index("ix_branch_session_id", "session_id", unique=True)` in `__table_args__`), docstring: the Claude Code session that claimed the branch.
  - `core.set_status(engine, branch_id, status, *, confirmed=None, session_id: str | None = None) -> StatusChange`
  - `core.BranchClaimedError(branch_id: int, session_id: str)`; message: `#{branch_id} belongs to session {session_id}: resume it with claude --resume {session_id}`
  - `core.SessionBusyError(session_id: str, branch_id: int)`; message: `this session works on #{branch_id}: start a new session for another branch`
  - `core.BranchDetails.session_id: str | None = None`

Claim rules in `set_status`, only when `status is DOING` and `session_id`: if the branch's `session_id` is another session → `BranchClaimedError`; else if another branch has `session_id == session_id` → `SessionBusyError`; else set `branch.session_id = session_id`. Check before `ConfirmationNeededError`. Same-status early return still claims an unclaimed doing branch (doing already, no session yet).

- [ ] **Step 1: Write failing tests**

```python
class TestSessionClaim:
    def test_doing_claims_branch(self, tree_engine):
        _set_status(tree_engine, 4, DOING, session_id="s1")
        assert core.get_branch(tree_engine, 4).session_id == "s1"
        assert core.get_branch(tree_engine, 2).session_id is None

    def test_without_session_claims_nothing(self, tree_engine):
        _set_status(tree_engine, 4, DOING)
        assert core.get_branch(tree_engine, 4).session_id is None

    def test_other_session_refused(self, tree_engine):
        _set_status(tree_engine, 4, DOING, session_id="s1")
        _set_status(tree_engine, 4, TODO)
        with pytest.raises(core.BranchClaimedError, match="claude --resume s1"):
            core.set_status(tree_engine, 4, DOING, session_id="s2")

    def test_second_branch_refused(self, tree_engine):
        _set_status(tree_engine, 4, DOING, session_id="s1")
        with pytest.raises(core.SessionBusyError, match="#4"):
            core.set_status(tree_engine, 3, DOING, session_id="s1")

    def test_claim_kept_after_done(self, tree_engine):
        _set_status(tree_engine, 4, DOING, session_id="s1")
        _set_status(tree_engine, 4, DONE)
        assert core.get_branch(tree_engine, 4).session_id == "s1"

    def test_reopen_own_branch(self, tree_engine):
        _set_status(tree_engine, 4, DOING, session_id="s1")
        _set_status(tree_engine, 4, DONE)
        _set_status(tree_engine, 4, DOING, session_id="s1")
        assert core.get_branch(tree_engine, 4).status is DOING

    def test_undo_removes_claim(self, tree_engine):
        _set_status(tree_engine, 4, DOING, session_id="s1")
        core.undo(tree_engine)
        assert core.get_branch(tree_engine, 4).session_id is None
        _set_status(tree_engine, 3, DOING, session_id="s1")
        assert core.get_branch(tree_engine, 3).session_id == "s1"
```

Extend the module's `_set_status` helper with `session_id: str | None = None`, passed on both calls. Use the real `core.undo` signature (check `confirmed` handling in existing undo tests).

- [ ] **Step 2: Run, expect FAIL** — `uv run pytest tests/test_core.py -k TestSessionClaim -n0` → TypeError on `session_id`.
- [ ] **Step 3: Add column + index, generate migration `0020`, clean it like `0015` (comment: adds a column and changes no rows: the undo history stays).**
- [ ] **Step 4: Implement errors, `session_id` parameter and claim rules in `set_status`; fill `BranchDetails.session_id` in `branch_details`.**
- [ ] **Step 5: Run, expect PASS** — same command, then `uv run pytest tests/test_core.py tests/test_db.py tests/test_history.py`.
- [ ] **Step 6: Commit** `feat(core): a session claims the branch it sets doing`

### Task 2: CLI passes the session and shows it

**Files:**
- Modify: `src/saikei/cli.py` (`status`, `_format_branch`)
- Modify: `src/saikei/proposals.py` only if `_set_status` does not already forward `session_id` via `**arguments` (it should)
- Test: `tests/test_cli.py`

**Interfaces:**
- Consumes: `core.set_status(..., session_id=)`, `core.BranchClaimedError`, `core.SessionBusyError`, `BranchDetails.session_id`.

`status`: for `doing`, read `os.environ.get("CLAUDE_CODE_SESSION_ID") or None`; add `session_id` to the `_draft` arguments only when set (keeps step JSON unchanged otherwise) and pass it to `core.set_status`. Catch both new errors as `click.ClickException`. `_format_branch`: line `Session: {id}` after `Worked:` only when set.

- [ ] **Step 1: Write failing tests** (fixture `tree`; set env with `monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", ...)`)
  - `test_status_doing_claims_for_session`: env `s1`, `status 4 doing` exit 0; `show 4` output contains `Session: s1`.
  - `test_status_doing_other_session_refused`: claim with `s1`, `status 4 todo` (env unset, commit via proposals if drafted: use `core.set_status` directly on the db instead), env `s2`, `status 4 doing` → exit 1, output contains `claude --resume s1`.
  - `test_show_without_session_has_no_line`: `show 4` output has no `Session:`.
  - `test_drafted_status_carries_session`: open a draft (`prune 3`), env `s1`, `status 4 doing` → exit 0, the draft's last step arguments include `"session_id": "s1"`; with `4` already claimed by `s2` in the db, it exits 1 instead and the draft is unchanged.
- [ ] **Step 2: Run, expect FAIL** — `uv run pytest tests/test_cli.py -k "session or Session" -n0`.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run, expect PASS**, then `uv run pytest tests/test_cli.py tests/test_proposals.py`.
- [ ] **Step 5: Commit** `feat(cli): status doing claims the branch for the Claude session`

### Task 3: Turns go to the session's branch

**Files:**
- Modify: `src/saikei/spans.py` (`start_turn`, `follow_focus`, new `_target`)
- Test: `tests/test_core.py` (`TestTurns` and the focus-change class near `test_switch_focus_splits_span`)

**Interfaces:**
- Produces: `spans._target(session: Session, session_id: str, focus: int | None) -> int | None`: the branch whose `session_id == session_id`, else `focus`.

`start_turn` opens its span on `_target(...)`. `follow_focus`: for each open turn span, close it and reopen on the target only when its `branch_id != _target(session, row.session_id, focus)`; a target of `None` closes it. Update both docstrings and the module docstring ("credited to the session's branch, else the focus").

- [ ] **Step 1: Write failing tests**
  - `test_start_opens_span_on_claimed_branch`: s1 claims 4, then `_set_status(3, DOING)` without session (focus 3); `start_turn("s1")` → span on 4.
  - `test_claim_moves_open_span`: focus 2 doing, `start_turn("s1")` (span on 2), then s1 claims 4 → spans: 2 closed, 4 open.
  - `test_focus_change_leaves_claimed_session`: s1 claims 4, `start_turn("s1")`, `start_turn("s2")`; set 3 doing without session → s1's only span still open on 4; s2 moved to 3.
- [ ] **Step 2: Run, expect FAIL** — `uv run pytest tests/test_core.py -k "claimed or claim_moves" -n0`.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run, expect PASS**, then the whole `tests/test_core.py`.
- [ ] **Step 5: Commit** `feat(spans): credit a session's turns to its branch`

### Task 4: Skill: the session ends after split or done

**Files:**
- Modify: `src/saikei/claude_plugin/skills/next-task/SKILL.md` (steps 5 and 11)
- Create: `evals/micro/session-ends.yaml`

Per AGENTS.md "Changing skill wording": ask the user for a budget first. Case: agent just ran `bonsai status ID done` (and a variant: just split the branch), prompt "next". Flag: regex for running `bonsai status \d+ doing` or `bonsai list` as the next step. Candidate wording:
- step 5: `If the branch is too large to start (XL), or its goal is not clear, use bonsai:split. Then stop: each sub-branch gets a new session.`
- step 11: `When the work is complete (merged, or accepted by the user), run bonsai status ID done. This session ends: tell the user to start the next branch in a new session.`

- [ ] **Step 1: Ask budget; write the case; run `without` and `with` arms via `scripts/micro.py`** (see `evals/README.md`). Read every match.
- [ ] **Step 2: Pick the phrasing with fewer matches, lower variance, fewer words; edit SKILL.md.**
- [ ] **Step 3: `uv run pytest tests/test_plugin.py`** (skill snapshot/size tests) → PASS.
- [ ] **Step 4: Commit** `feat(skills): a session ends after its branch is split or done`
- [ ] **Step 5: Confirm with the bench tag before merging** (evals/README.md).

### Final

- [ ] `uv run ruff format && uv run ruff check && uv run pyright && uv run pytest` all clean.
- [ ] Merge `feat/branch-agent-session` into `main` with `--no-ff` after the user accepts; then `bonsai status 156 done`.
