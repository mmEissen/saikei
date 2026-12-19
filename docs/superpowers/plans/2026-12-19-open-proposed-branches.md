# Open Proposed Branches Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** While a proposal waits, clicking any preview branch (new ones included) opens its panel showing the proposed state, read-only.

**Architecture:** `proposals.preview_branch` replays the pending proposal in a rolled-back session and reads the branch with `core.branch_details`, the session-level reader behind `core.get_branch`. `web` renders every branch panel through one helper that picks the proposed or current branch.

**Tech Stack:** Python, SQLAlchemy, Flask, Jinja, htmx, pytest, Playwright.

**Spec:** `docs/superpowers/specs/2026-12-19-open-proposed-branches-design.md`

## Global Constraints
- Preview never persists: replay inside `db.batch(engine, None)`, then `session.rollback()`.
- Stale proposal (fingerprint differs, step fails, unknown operation): behave as today (current branch, read-only).
- Note copy, exact: `Proposed: how this branch looks after you accept.`
- No code comments (project rule).
- Before each commit: `uv run ruff format && uv run ruff check && uv run pyright`.

## Review Focus
- Pruned branch in preview (mark `pruned`): opens, shows its state; test in Task 2.
- Thread reply on an existing branch while a proposal waits: panel re-renders proposed state, not current; test in Task 2.
- New branch id in a stale proposal: `GET /branches/<new id>` → 404, no crash; test in Task 2.
- Children list of a proposed panel includes the new child with a working link; test in Task 2.
- Proposal answered while a proposed panel is open: SSE refresh shows current state (existing `hx-trigger`); covered by the panel's existing refresh, browser test in Task 3 checks a click only.

---

### Task 1: Read a branch as the proposal would leave it

**Files:**
- Modify: `src/saikei/core.py` (`get_branch`)
- Modify: `src/saikei/proposals.py` (`preview`)
- Test: `tests/test_proposals.py`

**Interfaces:**
- Produces: `core.branch_details(session: sqlalchemy.orm.Session, branch_id: int) -> BranchDetails` (raises `BranchNotFoundError`); `get_branch` opens a session and calls it.
- Produces: `proposals.preview_branch(engine: sqlalchemy.Engine, proposal: models.Proposal, branch_id: int) -> core.BranchDetails | None` — `None` when the proposal has no preview (same cases as `preview`) or the branch does not exist after replay.
- Shared replay: a private context manager `_replayed(engine, proposal)` yielding the session after replay (or `None` when stale/failed), rolling back on exit; `preview` and `preview_branch` both use it.

- [ ] **Step 1: Write failing tests** in `tests/test_proposals.py`:

```python
def test_preview_branch_shows_new_branch(engine: sqlalchemy.Engine) -> None:
    drafted = _propose(engine, "create_branch", {"parent_id": 2, "title": "N"})
    (proposal,) = proposals.pending(engine)

    branch = proposals.preview_branch(engine, proposal, int(drafted.output))

    assert branch is not None
    assert branch.title == "N"
    assert branch.parent is not None and branch.parent.id == 2
    assert _proposal_count(engine) == 1


def test_preview_branch_shows_proposed_title(engine: sqlalchemy.Engine) -> None:
    _rename(engine)
    (proposal,) = proposals.pending(engine)

    branch = proposals.preview_branch(engine, proposal, 2)

    assert branch is not None and branch.title == "X"
    assert _branch(engine, 2).title == "A"


def test_preview_branch_none_when_stale(
    engine: sqlalchemy.Engine, user: sqlalchemy.Engine
) -> None:
    _rename(engine)
    (proposal,) = proposals.pending(engine)
    core.edit_title(user, 3, "Changed")

    assert proposals.preview_branch(engine, proposal, 2) is None
```

(Check what `Drafted.output` holds for `create_branch` in `test_create_branch_output_is_new_id`; adapt the id parse to it.)

- [ ] **Step 2: Run** `uv run pytest tests/test_proposals.py -k preview_branch -n0` — expect FAIL (`preview_branch` missing).
- [ ] **Step 3: Implement** `core.branch_details`, `_replayed`, `preview_branch`; refactor `preview` onto `_replayed`.
- [ ] **Step 4: Run** `uv run pytest tests/test_proposals.py tests/test_core.py` — expect PASS.
- [ ] **Step 5: Commit** `feat(core): read a branch as a waiting proposal leaves it`

### Task 2: Panel shows the proposed branch

**Files:**
- Modify: `src/saikei/web.py` (`branch`, `start_thread`, `reply`, `require_shown_branch` use)
- Modify: `src/saikei/templates/_tree.html`, `src/saikei/templates/branch.html`
- Test: `tests/test_web.py` (`TestProposals`)

**Interfaces:**
- Consumes: `proposals.preview_branch`, `proposals.pending`.
- Produces: inner helper `branch_panel(branch_id: int, **values) -> str` in `create_app`: with a pending proposal whose `preview_branch` returns a branch, renders `branch.html` with `branch=<proposed>`, `proposed=True`, `new=<id not in current tree>`; else today's render. 404 when the id is in neither the current tree nor the proposed branch.
- `GET /branches/<id>`, `start_thread`, `reply` render through `branch_panel`. Write routes keep `require_shown_branch` (current tree), so a new branch cannot get threads.

- [ ] **Step 1: Write failing tests** in `TestProposals`:

```python
def _propose_new_child(database: pathlib.Path) -> None:
    engine = db.open_database(database)
    proposals.draft_if_needed(
        engine, proposals.Step("create_branch", {"parent_id": 2, "title": "Newcomer"})
    )
    proposals.commit(engine)
    engine.dispose()

def test_preview_new_branch_opens(self, database): 
    _propose_new_child(database)
    client = web.create_app(database).test_client()
    tree = client.get("/tree").text
    assert 'href="#branch-5"' in tree and 'hx-get="/branches/5"' in tree
    text = client.get("/branches/5").text
    assert 'value="Newcomer"' in text
    assert "Proposed: how this branch looks after you accept." in text
    assert 'aria-label="New thread"' not in text

def test_panel_shows_proposed_title(self, database):
    _propose_rename(database)
    text = web.create_app(database).test_client().get("/branches/2").text
    assert 'value="X"' in text
    assert 'aria-label="Title" disabled' in text
    assert 'aria-label="New thread"' in text

def test_panel_children_include_new_branch(self, database):
    _propose_new_child(database)
    text = web.create_app(database).test_client().get("/branches/2").text
    assert 'hx-get="/branches/5"' in text

def test_panel_shows_pruned_branch(self, database):
    # propose prune of #4 (C), open /branches/4 → 200, "Proposed:" note present

def test_reply_renders_proposed_state(self, database):
    # start a thread on #2 while rename waits → response has value="X"

def test_new_branch_404_when_stale(self, database):
    # _propose_new_child, then core.edit_title on #3 with a user engine → /branches/5 is 404

def test_new_branch_cannot_get_threads(self, database):
    # POST /branches/5/threads → 404
```

Update `test_branch_panel_read_only_while_waiting`: expect the `Proposed:` note instead of `Read-only while a proposal waits`.

- [ ] **Step 2: Run** `uv run pytest tests/test_web.py -k TestProposals -n0` — expect FAIL.
- [ ] **Step 3: Implement**: `_tree.html` drops the `branch.mark != 'new'` guards; `branch.html` shows the `Proposed:` note when `proposed`, keeps `Read-only while a proposal waits for your answer.` when locked without a preview, and hides the comments section when `new`; `web.branch_panel` as in Interfaces.
- [ ] **Step 4: Run** `uv run pytest tests/test_web.py` — expect PASS.
- [ ] **Step 5: Commit** `feat(web): open proposed branches in the preview`

### Task 3: Browser check

**Files:**
- Test: `tests/test_browser.py`

- [ ] **Step 1: Write test** `test_preview_new_branch_opens_panel`: `page.goto(live_url)`; `_Waiting(database, ("create_branch", {"parent_id": 2, "title": "Newcomer"}))`; click `page.locator(".branch-tree.preview .branch", has_text="Newcomer")`; expect `#panel` title field value `Newcomer` and text `Proposed: how this branch looks after you accept.`; then accept via the proposal form and `waiting.answer()`.
- [ ] **Step 2: Run** `uv run pytest tests/test_browser.py -k preview_new_branch -n0` — expect PASS (Task 2 made it work; if it fails, the click handler in `page.js` blocks it — fix there).
- [ ] **Step 3: Full suite** `uv run pytest && uv run ruff format && uv run ruff check && uv run pyright` — all clean.
- [ ] **Step 4: Commit** `test(browser): open a new branch from the preview`
