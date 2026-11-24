# Branch dragging with sub-branches Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Shift-drag (and `--with-children` in the CLI) moves a branch with all its open descendants as one compact block of rows.

**Architecture:** `core._place` gains a `with_descendants` flag that lifts every open descendant (not only those at or below the branch) into rows directly above the branch. `move_branch` and `reparent_branch` pass it through; the web endpoints read form field `with_children`, the CLI has `--with-children`, page.js sends the field when shift is held at release and slides descendants along while shift is held.

**Tech Stack:** Python, SQLAlchemy, Flask + htmx, click, vanilla JS, pytest + Playwright.

**Spec:** `docs/superpowers/specs/2026-11-24-subtree-drag-design.md`

## Global Constraints
- Done branches never move.
- Same drop spots and clamps as plain drag; plain drag/move/reparent unchanged when the flag is off.
- One request = one undo step.
- Form field `with_children` (value `"1"` = on, absent = off); CLI flag `--with-children` on `move` and `reparent`.
- Commands: `uv run pytest`, `uv run ruff format && uv run ruff check`, `uv run pyright`.

## Review Focus
- Descendant tied with an unrelated branch: the unrelated branch keeps its row; only the descendant leaves it (Task 1 test).
- Done descendant: stays in its row (Task 1 test).
- Grandchildren: block keeps descendants' relative order and ties (Task 1 test).
- Doing branch shift-reparent needing confirm: the Confirm button must resend `with_children` (Task 2 test).
- Shift released before drop: no `with_children` in the request (Task 3 test).

---

### Task 1: Core flag

**Files:**
- Modify: `src/saikei/core.py` (`move_branch` ~212, `_place` ~279, `reparent_branch` ~593)
- Test: `tests/test_core.py` (`TestMoveBranch`, `TestReparentBranch`)

**Interfaces:**
- Produces: `move_branch(engine, branch_id, placement, target_id, *, with_descendants: bool = False) -> MoveResult`; `reparent_branch(engine, branch_id, parent_id, *, confirmed: str | None = None, with_descendants: bool = False) -> Reparent`; `_place(rows, branch, row, *, tie, with_descendants: bool = False)`.

- [ ] **Step 1: Failing tests** in `TestMoveBranch` (use `_plant`, `_rows`; set done via existing `_update(engine, title, status=models.Status.DONE)` if that is how other tests do it):

```python
def test_with_descendants_moves_block(self, project_engine):
    ids = _plant(project_engine, [["C"], ["A"], ["B"], ["Root"]], {"A": "Root", "B": "Root", "C": "A"})
    core.move_branch(project_engine, ids["A"], core.Placement.BELOW, ids["B"], with_descendants=True)
    assert _rows(project_engine) == [["B"], ["C"], ["A"], ["Root"]]

def test_without_flag_children_stay(self, project_engine):  # same setup, no flag
    ...
    assert _rows(project_engine) == [["C"], ["B"], ["A"], ["Root"]]

def test_with_descendants_leaves_unrelated_tie(self, project_engine):
    ids = _plant(project_engine, [["C", "X"], ["A"], ["B"], ["Root"]], {"A": "Root", "B": "Root", "X": "Root", "C": "A"})
    core.move_branch(project_engine, ids["A"], core.Placement.BELOW, ids["B"], with_descendants=True)
    assert _rows(project_engine) == [["X"], ["B"], ["C"], ["A"], ["Root"]]

def test_with_descendants_keeps_order_and_ties(self, project_engine):
    ids = _plant(project_engine, [["E"], ["D", "F"], ["X"], ["C"], ["A"], ["B"], ["Root"]],
                 {"A": "Root", "B": "Root", "X": "Root", "C": "A", "D": "C", "F": "C", "E": "D"})
    core.move_branch(project_engine, ids["A"], core.Placement.BELOW, ids["B"], with_descendants=True)
    assert _rows(project_engine) == [["X"], ["B"], ["E"], ["D", "F"], ["C"], ["A"], ["Root"]]

def test_with_descendants_leaves_done_descendant(self, project_engine):
    # C done (child of A), D open (child of A); rows [["C"], ["D"], ["A"], ["B"], ["Root"]]
    # move A below B with flag -> [["C"], ["B"], ["D"], ["A"], ["Root"]]
```

In `TestReparentBranch`:

```python
def test_with_descendants_moves_block(self, project_engine):
    ids = _plant(
        project_engine,
        [["D"], ["X"], ["A"], ["C"], ["B"], ["Root"]],
        {"A": "Root", "B": "Root", "X": "Root", "C": "B", "D": "A"},
    )
    core.reparent_branch(project_engine, ids["A"], ids["C"], with_descendants=True)
    assert _rows(project_engine) == [["X"], ["D"], ["A"], ["C"], ["B"], ["Root"]]
    # without the flag: [["D"], ["X"], ["A"], ["C"], ["B"], ["Root"]]
```

- [ ] **Step 2:** `uv run pytest tests/test_core.py -k with_descendants` → FAIL (unexpected keyword).
- [ ] **Step 3: Implement.** `_place` with flag: lift open descendants from *all* rows (not only `rows[row:]`), keeping their row order and ties; drop rows left empty; insert the lifted rows directly above the branch's row; renumber. Done descendants never lift. Pass the flag from `move_branch` and `reparent_branch`; update both docstrings.
- [ ] **Step 4:** `uv run pytest tests/test_core.py` → PASS.
- [ ] **Step 5:** Commit `feat: move a branch with its sub-branches`.

### Task 2: CLI and web flags

**Files:**
- Modify: `src/saikei/cli.py` (`move`, `reparent`), `src/saikei/web.py` (`move`, `reparent`), `src/saikei/templates/move_confirm.html`
- Test: `tests/test_cli.py`, `tests/test_web.py`

**Interfaces:**
- Consumes: Task 1 signatures.
- Produces: form field `with_children=1` on `POST /branches/<id>/move` and `/branches/<id>/parent`; confirm template renders it into `hx-vals` when set (web passes `with_children: bool` to the template).

- [ ] **Step 1: Failing tests.**
  - CLI (`move_project`: rows C(4), A(2), B(3), Root): `move 2 --below 3 --with-children` → exit 0, `_order` shows B, C, A, Root.
  - CLI: `reparent ... --with-children` passes through (one test).
  - Web (fixture rows C, A, B, Root): POST `/branches/2/move` `{"placement": "below", "target": "3", "with_children": "1"}` → 200, ranks B < C < A < Root.
  - Web: doing branch reparent with `with_children=1` → 409 body contains `"with_children"`; posting with token and flag applies the block move.
- [ ] **Step 2:** run them → FAIL.
- [ ] **Step 3:** Implement. CLI: `@click.option("--with-children", is_flag=True, help="Move its sub-branches along, directly above it.")`; mention it in both docstrings. Web: `flask.request.form.get("with_children") == "1"`.
- [ ] **Step 4:** `uv run pytest tests/test_cli.py tests/test_web.py` → PASS.
- [ ] **Step 5:** Commit `feat: --with-children for move and reparent`.

### Task 3: Shift-drag in the UI

**Files:**
- Modify: `src/saikei/static/page.js` (drag block ~291-490)
- Test: `tests/test_browser.py`

**Interfaces:**
- Consumes: `with_children` form field (Task 2).

- [ ] **Step 1: Failing browser tests** (fixture rows C(4), A(2), B(3), Root(1)); add a `shift: bool` param to `_drag_to` that holds `page.keyboard.down("Shift")` across the drag:
  - `test_shift_drag_moves_subtree`: shift-drag A to the gap below B → C's `data-row` < A's, B's `data-row` < C's.
  - `test_drag_without_shift_leaves_children`: same drag, no shift → C row 0 stays above B.
  - `test_shift_released_before_drop`: press shift, move halfway, release shift, finish → captured `/move` request body has no `with_children`.
  - `test_shift_drag_slides_children`: mid-drag with shift held, C's element has a non-empty `style.transform`; without shift, empty.
- [ ] **Step 2:** `uv run pytest tests/test_browser.py -k shift` → FAIL.
- [ ] **Step 3:** Implement. At drag start collect open descendant `.branch` elements (reuse the subtree walk from `reparentTargets`; extract it into `subtreeIds(g)`). On each pointermove, read `event.shiftKey`: apply the same translate to descendants when held, clear it otherwise; also listen to `keydown`/`keyup` for Shift to toggle without moving. `endDrag` clears descendants' transforms. On pointerup with `event.shiftKey`, add `with_children: "1"` to both `/move` and `/parent` values; with shift, send the move even when `spot.unchanged` (it may compact the block). Update the comment block above the drag code.
- [ ] **Step 4:** `uv run pytest tests/test_browser.py` (all three engines) → PASS; full `uv run pytest`, ruff, pyright clean.
- [ ] **Step 5:** Commit `feat: shift-drag moves a branch with its sub-branches`.
