# Draft Proposals Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Tree changes collect into one draft proposal; `bonsai commit` sends it and waits; the user accepts or rejects it as a whole.

**Architecture:** `db.batch` runs several core operations in one session (their commits become flushes). `proposals` replays a proposal's operation list inside a batch: in savepoints that are rolled back for drafting and commit, for real on accept (one commit, one undo step). The CLI routes tree changes into the draft; the UI lists a proposal's summaries.

**Tech Stack:** Python, SQLAlchemy, Alembic, click, Flask + htmx, pytest, Playwright.

**Spec:** `docs/superpowers/specs/2026-11-28-draft-proposals-design.md` (builds on `docs/superpowers/specs/2026-11-28-one-command-proposal-design.md`)

## Global Constraints

- Hint, printed once by the command that opens a draft: `Added to a draft proposal. Add more changes, then run bonsai commit to send it to the user (bonsai discard drops it).`
- Waiting refusal keeps #136's text: `proposal #N is waiting for the user's answer; propose the next change once it is answered`.
- Rejected: `Rejected: REASON` / `Rejected`, exit 1. Stale: `Not applied: the tree changed`, exit 1. Accepted commit: no output, exit 0.
- Accept is one commit, one undo step labelled `proposal #N`; any operation error → nothing applied, proposal stale.
- Migration `0017_draft_proposals.py`, `rev_id="0017"`; converts rows and deletes every row of `change`.
- Proposal rows are written with Core statements on `session.connection()`.
- Do not bump the version.

## Review Focus

- A draft whose earlier operation no longer replays (user pruned its branch): adding to it says the draft is broken and names `bonsai discard`; it does not blame the new command. → Task 3 `test_broken_draft_names_discard`.
- `bonsai branch` then `bonsai edit estimate NEW`: the estimate joins the draft and the accepted tree has it. → Task 3 `test_branch_then_estimate_new_branch`.
- Id printed while drafting ≠ id created (a branch was created and undone in between): the fingerprint includes the id counter, so accept goes stale. → Task 3 `test_id_counter_change_makes_stale`.
- Accept where the 2nd of 3 operations fails: tree unchanged, stale. → Task 2 `test_accept_all_or_nothing`.
- Free command while a proposal waits: refused, nothing applied. → Task 4 `test_free_command_refused_while_waiting`.

---

### Task 1: `db.batch` replaces `dry_run` and `guarded`

**Files:** Modify `src/saikei/db.py`, `src/saikei/proposals.py`; Test `tests/test_db.py`, `tests/test_proposals.py`

**Interfaces:**
- Produces: `db.batch(engine: Engine, label: str | None) -> AbstractContextManager[Session]`: opens a locked session (tracked by `history.track(session, label)` when `label` is not None) and makes every `locked_session`/`write_session` opened inside (same context) yield that same session, with its `commit` replaced by `flush` for the inner block and no second `track`. The caller commits; leaving without commit rolls back. `db.dry_run`, `db.DryRunCommit`, `db.guarded` are removed.
- `proposals.propose` and `proposals.accept` keep their #136 behaviour, rebuilt on `batch`: propose = untracked batch, fingerprint, replay in `session.begin_nested()` rolled back, insert, commit; accept = batch labelled `proposal #N`, check, replay, mark accepted with output, commit.

- [ ] **Step 1: Replace `TestDryRun`/`TestGuarded` in `tests/test_db.py` with `TestBatch`:** `test_inner_writes_join` (two `core.edit_title` in `batch(engine, "x")` then `session.commit()` → both titles changed, exactly one new `change` row labelled `x`); `test_rollback_without_commit` (no commit → titles unchanged); `test_untracked_records_no_history` (`label=None`, commit → no new `change` row); `test_other_threads_not_joined` (a write from another thread during the batch blocks until the batch ends: run `core.edit_goal` in a thread, assert it finishes only after the block).
- [ ] **Step 2: Run** `uv run pytest tests/test_db.py -n0 -q -k Batch` → FAIL (`AttributeError: batch`).
- [ ] **Step 3: Implement `batch`; port `propose`/`accept`;** remove `dry_run`/`guarded` and their tests.
- [ ] **Step 4: Run** `uv run pytest -q` → PASS (all #136 tests unchanged).
- [ ] **Step 5: Commit** `refactor: one batch session replaces dry run and guard hooks`.

### Task 2: Operation lists, draft status, single-commit accept

**Files:** Modify `src/saikei/models.py`, `src/saikei/proposals.py`, `src/saikei/cli.py` (`_propose` reads lists); Create `src/saikei/migrations/versions/0017_draft_proposals.py`; Test `tests/test_proposals.py`, `tests/test_db.py`

**Interfaces:**
- Produces:
  - `models.ProposalStatus.DRAFT = "draft"`.
  - `models.Proposal.operations: list[dict]` (`{"operation": str, "arguments": dict}`), `summaries: list[str]`; columns `operation`, `arguments`, `summary`, `output` removed.
  - `proposals.Step` = frozen dataclass `(operation: str, arguments: dict[str, object])`.
  - `proposals._replay(engine, session, steps: list[Step]) -> list[Replayed]`, `Replayed = (step: Step, summary: str, output: str)` with confirmation tokens filled into `step.arguments`. Each step runs in its own savepoint; a confirmation error rolls that savepoint back and reruns with the token. Raises `ReplayError(index: int, error: Exception)` on a failing step.
  - `proposals.accept`: one batch labelled `proposal #N`: check pending (alive pid) and fingerprint, replay, set ACCEPTED, commit. `ReplayError` or `StaleError` → rollback, then mark stale; return `STALE`.
  - `proposals.await_proposal(engine, id, *, poll_seconds=0.5)`: returns once status is not pending; `output_grace_seconds` removed.
- Migration: create new columns, fill `operations=[{"operation": operation, "arguments": arguments}]`, `summaries=[summary]`, drop old columns (`batch_alter_table`), `DELETE FROM change`.

- [ ] **Step 1: Tests:** in `tests/test_proposals.py` adapt `_proposal(...).summary` → `.summaries == [...]`, drop the output/grace tests; add `test_accept_all_or_nothing` (insert a pending proposal with steps `edit_title #2 "X"`, `edit_title #99 "Y"`, `edit_goal #3 "g"` directly; `accept` → `STALE`; #2 title `"A"`; no new `change` row) and `test_accept_is_one_undo_step` (two steps accepted → one new `change` row labelled `proposal #N`). In `tests/test_db.py`: head is `"0017"`; `test_0017_converts_proposal` (database at 0016 with one row → after upgrade `operations == [{"operation": "edit_goal", "arguments": {...}}]`, `summaries == [old summary]`, `change` empty).
- [ ] **Step 2: Run** `uv run pytest tests/test_proposals.py tests/test_db.py -n0 -q` → FAIL.
- [ ] **Step 3: Implement** model, migration (generate per AGENTS.md, then add the data steps), `Step`, `_replay`, `ReplayError`, accept, await; `propose(engine, operation, arguments)` stores one step.
- [ ] **Step 4: Run** `uv run pytest -q` → PASS.
- [ ] **Step 5: Commit** `feat: proposals hold a list of operations, accepted in one commit`.

### Task 3: Draft lifecycle

**Files:** Modify `src/saikei/proposals.py`; Test `tests/test_proposals.py`

**Interfaces:**
- Consumes: `batch`, `Step`, `_replay`, `ReplayError` (Tasks 1–2).
- Produces:
  - `OPERATIONS` gains `edit_estimate` (`size`: value or `None`; summary `Set estimate of #ID to S` / `Clear estimate of #ID`) and `edit_details` takes `append` (summary `Add to details of #ID` when set); `set_status` accepts every status.
  - `ASK_FIRST: frozenset[str]` = names of operations that open a draft: `create_branch`, `move_branch`, `reparent_branch`, `prune_branch`, `restore_branch`, `edit_title`, `edit_goal`, plus `set_status` with status `todo` and `edit_details` without `append` (decided by `asks_first(step: Step) -> bool`).
  - `Drafted` = frozen dataclass `(proposal_id: int, opened: bool, output: str)`.
  - `draft_if_needed(engine, step: Step) -> Drafted | None`: in one untracked batch: raise `ProposalWaitingError` if a proposal waits; if no draft is open and not `asks_first(step)` → return `None` (caller applies directly); else replay draft steps + `step` in a rolled-back savepoint: a failure at the new step re-raises its core error (draft unchanged); a failure at an earlier step raises `DraftBrokenError(index, error)` whose message ends `run bonsai discard to drop the draft`; on success insert or update the single DRAFT row (operations, summaries, fingerprint) and commit; return `Drafted` with the new step's output.
  - `commit(engine) -> int`: in one untracked batch: refuse `ProposalWaitingError`; `NoDraftError` if none; replay (failure → `DraftBrokenError`), store recomputed steps/summaries, fingerprint, status PENDING, `waiting_pid=os.getpid()`; commit; return id.
  - `discard(engine) -> None`: deletes the DRAFT row; `NoDraftError` if none.
  - `fingerprint` also hashes `SELECT seq FROM sqlite_sequence WHERE name='branch'`.
  - `propose` from #136 is removed (CLI moves to `draft_if_needed` + `commit` in Task 4).

- [ ] **Step 1: Tests** (each with the `database` fixture tree): `test_ask_first_opens_draft` (`Drafted.opened is True`, tree unchanged, one DRAFT row); `test_second_change_joins` (`opened is False`, 2 operations); `test_free_change_direct_without_draft` (`draft_if_needed(edit_estimate)` → `None`); `test_free_change_joins_open_draft`; `test_invalid_step_leaves_draft` (`edit_title ""` → `core.EmptyTitleError`, draft still 1 operation); `test_broken_draft_names_discard` (draft prunes #3; user prunes #3 directly; next add raises `DraftBrokenError`, message contains `bonsai discard`); `test_branch_then_estimate_new_branch` (draft `create_branch` → output `"5"`; `edit_estimate 5 "s"` joins; commit; accept → #5 exists with estimate S); `test_id_counter_change_makes_stale` (draft `create_branch`; commit; user creates and undoes a branch; accept → `STALE`); `test_commit_without_draft` (`NoDraftError`); `test_discard`; `test_waiting_refuses_draft_and_free` (after commit, `draft_if_needed` for both kinds raises `ProposalWaitingError`); `test_commit_recomputes_tokens` (draft `prune 2`, user sets #4 doing, commit → stored token equals `core.Prune` token for the current tree; accept applies).
- [ ] **Step 2: Run** `uv run pytest tests/test_proposals.py -n0 -q` → FAIL.
- [ ] **Step 3: Implement** per Interfaces.
- [ ] **Step 4: Run** `uv run pytest tests/test_proposals.py -n0 -q` → PASS; pyright clean.
- [ ] **Step 5: Commit** `feat: draft proposals collect tree changes until commit`.

### Task 4: CLI routes changes into the draft; `commit` and `discard`

**Files:** Modify `src/saikei/cli.py`; Test `tests/test_cli.py`, `tests/conftest.py`

**Interfaces:**
- Consumes: `draft_if_needed`, `commit`, `discard`, `Drafted`, errors (Task 3), `await_proposal`.
- Produces: helper `_draft(engine, operation, **arguments) -> bool`: returns `False` when the change is not drafted (the command then runs its existing direct code); else prints `Drafted.output` (if any) and, when `opened`, the hint; `ProposalWaitingError`/`DraftBrokenError` → `ClickException`. Every tree-changing command calls it first: `branch`, `move`, `reparent`, `status`, `prune`, `restore`, `edit title|goal|details|estimate`. New commands `bonsai commit` (waits, prints as Global Constraints) and `bonsai discard` (prints `Discarded the draft (N changes).`). `--confirm` stays accepted and ignored inside a draft.
- conftest `answering`: unchanged (answers pending proposals). CLI fixtures that apply ask-first commands run `bonsai commit` where they used to rely on the per-command wait.

- [ ] **Step 1: Tests** in `tests/test_cli.py` `TestDrafts`: `test_first_command_prints_hint` (`branch 1 New` → output `"5\n" + HINT + "\n"`, exit 0); `test_second_command_no_hint`; `test_commit_accepted` (with `answering(accept)` → exit 0, output `""`, branch exists); `test_commit_rejected_prints_reason`; `test_commit_without_draft` (exit 1); `test_discard` (output `Discarded the draft (1 changes).` — wording: use `change`/`changes` by count); `test_free_command_direct_without_draft` (`edit estimate 2 s` applies, no proposal rows); `test_free_command_joins_draft`; `test_free_command_refused_while_waiting` (pending proposal from a thread's commit; `edit estimate 2 s` → exit 1, estimate unchanged). Update existing tests of ask-first commands to `invoke(command)` then `invoke(["commit"])` under `answering`.
- [ ] **Step 2: Run** `uv run pytest tests/test_cli.py -n0 -q -k TestDrafts` → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `uv run pytest -q` → PASS; ruff, pyright clean.
- [ ] **Step 5: Commit** `feat: bonsai commit and discard; changes join the draft`.

### Task 5: Panel lists a proposal's changes

**Files:** Modify `src/saikei/templates/proposals.html`, `src/saikei/static/page.css`; Test `tests/test_web.py`, `tests/test_browser.py`

**Interfaces:**
- Consumes: `models.Proposal.summaries`, `proposals.draft_if_needed`, `proposals.commit` (Tasks 2–3).
- Produces: each proposal row shows `<ul class="proposal-summaries">` with one `<li>` per summary; one Accept, reason, Reject per proposal (unchanged controls).

- [ ] **Step 1: Tests:** `tests/test_web.py::TestProposals::test_panel_lists_every_change` (two-step pending proposal → both summaries in `<li>`s); `tests/test_browser.py::test_two_change_proposal_accept` (draft `edit_title #2 "X"` + `edit_goal #3 "g"`, commit in `_Waiting`-style thread; both lines visible; Accept → #2 label `X`; answer accepted). Update `_Waiting` and existing browser/web tests to draft + commit.
- [ ] **Step 2: Run** `uv run pytest tests/test_web.py tests/test_browser.py -n0 -q -k "roposal or change_proposal"` → FAIL.
- [ ] **Step 3: Implement** template and CSS; screenshot once via `tests/scratch/`.
- [ ] **Step 4: Run** `uv run pytest -q` → PASS.
- [ ] **Step 5: Commit** `feat: proposal panel lists every change`.
