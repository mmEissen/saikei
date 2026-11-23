# Branch Prioritisation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Move a branch above, below or level with another branch's row, from the CLI and the web UI (drag and panel buttons), under the clamp + minimal-lift rules.

**Architecture:** One core function `core.move_branch` owns every rule; `core.step_branch` wraps it for one-row steps. The CLI command and two web endpoints only translate input and errors. The page script adds pointer dragging on the tree SVG, which posts to the move endpoint.

**Tech Stack:** Python, SQLAlchemy (SQLite), click, Flask + htmx + Jinja, plain JS. Tests: pytest, syrupy, click's CliRunner, Flask test client. No new dependencies. Explicit cases only, no randomised tests.

**Spec:** `docs/superpowers/specs/2026-11-23-prioritisation-design.md`

## Global Constraints

- Every rank write goes through `db.write_session` (holds the write lock from the first statement).
- *Visible* branch = what `core.tree_nodes` returns (not pruned, no pruned ancestor). Rows are distinct ranks among visible branches, lowest rank = top row.
- Branches that are not visible are never read for rules and never have their rank changed.
- Done branches never change row order or row membership.
- Refusals change nothing.
- Code style: `rules/general.md`, `rules/python.md`; tests use the Arrange / Act / Assert comment pattern in `Test<Thing>` classes like the existing tests.
- Verify each task with `poetry run pytest`, `poetry run ruff format && poetry run ruff check`, `poetry run pyright`.

## Review Focus

1. Moving a branch that is tied with others: its row-mates must stay in their row; only the mover leaves. → test in Task 1 (`test_leaving_tie_keeps_row_mates`).
2. Moving a branch relative to its own descendant or ancestor (tie with a child, tie with the grandparent): the rules must still give a valid tree. → Task 1 (`test_tie_with_own_child_lifts_it`, `test_tie_with_grandparent_is_clamped`).
3. Hidden branches (descendants of a pruned branch) must neither be lifted nor renumbered, and moving or targeting one is refused like a pruned branch. → Task 1 (`test_hidden_branches_untouched`, `test_refuses_hidden`).
4. Stale UI: a drop or button press for a branch that was pruned or moved meanwhile must return a clear error or a valid move, never a 500. → Task 4 (`test_move_target_missing_is_422`, `test_step_pruned_is_404`).
5. A click on a branch must still open the panel; drag only starts past the threshold. → Task 5 manual check (first item).

---

### Task 1: `core.move_branch`

**Files:**
- Modify: `src/saikei/core.py` (new types and functions after `create_branch`; extract a visibility helper from `tree_nodes`)
- Modify: `Notes.md` ("Decisions (from mockups)" → Priority)
- Test: `tests/test_core.py` (new `TestMoveBranch`)

**Interfaces:**
- Produces:
  - `class Placement(enum.StrEnum): ABOVE = "above"; BELOW = "below"; TIE = "tie"`
  - `@dataclasses.dataclass(frozen=True) class MoveResult: message: str | None` — `None` when placed as asked; otherwise the clamp explanation.
  - `class TrunkMoveError(Exception)` — message `"the trunk cannot be moved"`.
  - `class DoneBranchMoveError(BranchDoneError)` — `__init__(self, branch_id: int)`, message `f"branch {branch_id} is done; done branches keep their place"`. (Subclass so callers catching `BranchDoneError` still work.)
  - `class SameBranchMoveError(ValueError)` — message `"a branch cannot be moved relative to itself"`.
  - `def move_branch(engine: sqlalchemy.Engine, branch_id: int, placement: Placement, target_id: int) -> MoveResult`
  - `def _rows(session: sqlalchemy.orm.Session) -> list[list[models.Branch]]` — visible branches grouped by rank, top row first, each row ordered by id. Task 2 uses it.
  - Clamp messages (exact): parent clamp `f"placed directly above parent #{parent_id}"`; done clamp `"placed directly below the done branches"`.

- [ ] **Step 1: Write the failing tests**

Build trees with `core.init_project` + `core.create_branch`, set ranks/status directly with an update helper like `tests/test_web.py::_set`, and read the result as rows with a helper `_row_titles(engine) -> list[list[str]]` (visible branches grouped by rank, top first, titles sorted within a row). Tests in `TestMoveBranch`:

```python
# Tree for most tests (rows top-first): [c2], [x1], [c1], [B], [X], [Root]
# c1, c2 children of B; x1 child of X; B, X children of Root.

def test_above(...):       # move x1 ABOVE c2 -> [x1], [c2], [c1], [B], [X], [Root]
def test_below(...):       # move c2 BELOW x1 -> [x1], [c2], [c1], [B], [X], [Root]
def test_tie(...):         # move x1 TIE c2   -> [c2, x1], [c1], [B], [X], [Root]
def test_leaving_tie_keeps_row_mates(...):
    # start [c2, x1], ...; move x1 BELOW c1 -> [c2], [c1], [x1], [B], [X], [Root]
def test_parent_clamp(...):
    # move c1 BELOW B -> rows unchanged except c1 directly above B;
    # result.message == f"placed directly above parent #{B_id}"
def test_lift_keeps_order(...):
    # move B ABOVE c2 -> [c2], [c1], [B], [x1], [X], [Root]; message is None
def test_lift_keeps_interleaving(...):
    # move B ABOVE x1 (one row up) -> [c2], [x1], [c1], [B], [X], [Root]
def test_lift_keeps_ties(...):
    # c1, c2 tied below x1; move B ABOVE x1 -> [c1, c2], [B], [x1], [X], [Root]
def test_parent_moving_down_leaves_children(...):
    # [c2], [c1], [B], [x1], [X], [Root]; move B TIE X -> [c2], [c1], [x1], [B, X], [Root]
def test_done_clamp(...):
    # d (done, child of Root) in top row; move c1 ABOVE d
    # -> c1 in a new row directly below d's row; message == "placed directly below the done branches"
def test_done_ranks_untouched(...):  # any move leaves done branches' rows and order as before
def test_hidden_branches_untouched(...):
    # prune X (set pruned_at); x1 is hidden; record x1.rank and X.rank;
    # move B ABOVE c2 -> both ranks unchanged
@pytest.mark.parametrize(...)  # refusals, nothing changed (compare all ranks before/after)
def test_refusals(...):
    # missing branch -> BranchNotFoundError; missing target -> BranchNotFoundError
    # pruned branch / pruned target -> BranchPrunedError
    # done branch / done target -> DoneBranchMoveError
    # trunk -> TrunkMoveError; target == branch -> SameBranchMoveError
def test_refuses_hidden(...):  # x1 under pruned X -> BranchPrunedError
def test_no_change_is_fine(...):  # move c1 BELOW c2 when already there -> no error, rows same
def test_to_top(...):        # no done branches: move X ABOVE c2 -> X top row, x1 lifted above it:
                             # [x1], [X], [c2], [c1], [B], [Root]
def test_lift_grandchild(...):
    # add g (child of c1) in a new row directly above c1: [c2], [x1], [g], [c1], [B], [X], [Root]
    # move B ABOVE c2 -> [c2], [g], [c1], [B], [x1], [X], [Root]  (children and grandchild lifted in order)
def test_lift_leaves_row_mates(...):
    # c1 tied with x1: [c2], [c1, x1], [B], [X], [Root]; move B ABOVE c2
    # -> [c2], [c1], [B], [x1], [X], [Root]  (x1 stays, only c1 leaves its row)
def test_tie_with_own_child_lifts_it(...):
    # move B TIE c1 -> [c2], [x1], [c1], [B], [X], [Root]  (c1 lifted into a new row above B)
def test_tie_with_parent_is_clamped(...):   # c1 TIE B -> c1 directly above B, parent clamp message
def test_tie_with_grandparent_is_clamped(...):  # c1 TIE Root -> c1 directly above B, parent clamp message
def test_target_next_to_own_row(...):
    # mover alone in its row, target in the row directly below: x1 BELOW c1
    # -> [c2], [c1], [x1], [B], [X], [Root]  (row indices shift after x1's row disappears)
def test_done_clamp_several_done_rows(...):
    # d1, d2 done in rows 0 and 1; move c2 ABOVE d1 -> c2 directly below d2's row, done clamp message
def test_tie_just_below_done_is_not_clamped(...):
    # d done in row 0, c2 in row 1: move x1 TIE c2 -> [d], [c2, x1], ...; message is None
def test_doing_branch_moves(...):   # c2 status doing: move c2 BELOW x1 works like a to-do branch
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `poetry run pytest tests/test_core.py -k TestMoveBranch -v`
Expected: FAIL (`AttributeError: module 'saikei.core' has no attribute 'Placement'`)

- [ ] **Step 3: Implement**

Extract from `tree_nodes` a helper `_visible(branches: dict[int, models.Branch]) -> list[models.Branch]` (sorted by `(rank, id)`) and use it in both `tree_nodes` and `_rows`. `move_branch` runs in one `db.write_session`, refusals first (order: branch missing, target missing, `SameBranchMoveError`, not visible, trunk, done), then works on `rows` (list of lists of branches, index 0 = top) — this algorithm is the decision; write it as such:

```
remove B from its row (drop the row if empty)
p = index of B's parent's row;  d = index of the lowest row holding a done branch, or -1
r = index of T's row
want: ("new", i) with i = r for ABOVE, r + 1 for BELOW; or ("tie", r)
message = None
if want is at or above row d  (tie: r <= d; new: i <= d):  want = ("new", d + 1); message = done clamp
if want is at or below row p  (tie: r >= p; new: i > p):   want = ("new", p);     message = parent clamp
place B; let b = B's row index
lift = descendants of B (visible) in rows with index > b, keep their row grouping and order
remove them from their rows (drop empty rows), insert their groups as new rows directly above B's row
write rank = row index for every visible branch; commit
```

(After removing B, recompute `p`, `d`, `r` on the reduced list. Lifted descendants come only from rows below B, so removing them does not shift `b`.)

Update `Notes.md` Priority bullets: replace "A child is always above its parent. Moving a parent moves its subtree with it, keeping the subtree's internal order where possible." with "A child is always above its parent. Moving a branch lifts only the descendants that would end up below it, stacked directly above it in their own order; moving a parent down leaves its children where they are." Add: "Done branches never move; their order records the order work was done. To-do and doing branches stay below the done rows."

- [ ] **Step 4: Run tests to verify they pass**

Run: `poetry run pytest tests/test_core.py -v`
Expected: PASS (existing `tree_nodes` tests still pass after the extraction)

- [ ] **Step 5: Commit**

```bash
git add src/saikei/core.py tests/test_core.py Notes.md
git commit -m "feat: move branches by priority in core"
```

### Task 2: `core.step_branch`

**Files:**
- Modify: `src/saikei/core.py`
- Test: `tests/test_core.py` (new `TestStepBranch`)

**Interfaces:**
- Consumes: `move_branch`, `Placement`, `MoveResult`, `_rows` (Task 1).
- Produces:
  - `class Direction(enum.StrEnum): UP = "up"; DOWN = "down"; TIE_UP = "tie-up"`
  - `def step_branch(engine: sqlalchemy.Engine, branch_id: int, direction: Direction) -> MoveResult`
  - Edge messages (exact): `"already at the top"`, `"already at the bottom"`.

- [ ] **Step 1: Write the failing tests**

Same tree as Task 1. `TestStepBranch`:
- `test_up`: x1 UP → `[x1], [c2], [c1], [B], [X], [Root]`
- `test_down`: c2 DOWN → `[x1], [c2], [c1], ...`
- `test_tie_up`: x1 TIE_UP → `[c2, x1], [c1], ...`
- `test_up_from_tie`: start `[c2, x1], [c1]…`; c1 UP → `[c1], [c2, x1], …`
- `test_top_edge`: c2 UP → rows unchanged, `message == "already at the top"`
- `test_down_onto_parent_is_clamped`: c1 DOWN → unchanged, message is the parent clamp text
- `test_refusals`: same errors as `move_branch` for missing / pruned / done / trunk.

- [ ] **Step 2: Run tests to verify they fail**

Run: `poetry run pytest tests/test_core.py -k TestStepBranch -v`
Expected: FAIL (`no attribute 'Direction'`)

- [ ] **Step 3: Implement `step_branch`**

Read `_rows` in a plain session to find B's row `k` (refuse missing/hidden the same way as `move_branch`), pick any branch of row `k-1` (UP: `ABOVE`, TIE_UP: `TIE`) or `k+1` (DOWN: `BELOW`) and call `move_branch`; no such row → `MoveResult("already at the top" / "already at the bottom")`. The lookup and the move are separate transactions; `move_branch` re-checks everything, so a concurrent change at worst moves relative to a slightly older neighbour.

- [ ] **Step 4: Run tests to verify they pass**

Run: `poetry run pytest tests/test_core.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/saikei/core.py tests/test_core.py
git commit -m "feat: step branches one row in core"
```

### Task 3: `bonsai move`

**Files:**
- Modify: `src/saikei/cli.py`
- Test: `tests/test_cli.py` (new `TestMove`)

**Interfaces:**
- Consumes: `core.move_branch`, `core.Placement`, `core.MoveResult`, error classes (Task 1).
- Produces: `bonsai move ID (--above|--below|--tie) OTHER`.

- [ ] **Step 1: Write the failing tests**

`TestMove` (use the `project` fixture, create branches with `bonsai branch`):
- `test_above` / `test_below` / `test_tie`: exit 0, empty output, `core.list_branches` order/ranks as expected.
- `test_clamp_prints_message`: moving a child `--below` its parent → exit 0, output `"placed directly above parent #1\n"`.
- `test_requires_exactly_one_option`: none, or `--above 2 --tie 3` → exit 2.
- `test_refusals`: missing → exit 1 "does not exist"; trunk → exit 1 "trunk cannot be moved"; done → exit 1 "keep their place"; same → exit 1 "relative to itself".
- `test_no_project`: exit 1, "bonsai init".

- [ ] **Step 2: Run tests to verify they fail**

Run: `poetry run pytest tests/test_cli.py -k TestMove -v`
Expected: FAIL (exit 2, "No such command 'move'")

- [ ] **Step 3: Implement `move(branch_id: int, above: int | None, below: int | None, tie: int | None)`**

Three `click.option`s with `type=int`, `metavar="OTHER"`; exactly one given, else `click.UsageError`. Docstring: "Move branch ID to a new row above or below OTHER's row, or into OTHER's row (--tie)." Map `BranchNotFoundError`, `BranchPrunedError`, `BranchDoneError`, `TrunkMoveError`, `SameBranchMoveError` to `click.ClickException`; echo `result.message` when not `None`. Dispose the engine in `finally` like the other commands.

- [ ] **Step 4: Run tests to verify they pass**

Run: `poetry run pytest tests/test_cli.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/saikei/cli.py tests/test_cli.py
git commit -m "feat: bonsai move command"
```

### Task 4: Web endpoints, panel buttons, row data in the SVG

**Files:**
- Modify: `src/saikei/web.py`, `src/saikei/templates/branch.html`, `src/saikei/templates/tree.svg`, `src/saikei/static/page.css` (button row styling)
- Test: `tests/test_web.py` (new `TestMove`, `TestStep`, `TestMoveButtons`; snapshots in `tests/__snapshots__/test_web/` update)

**Interfaces:**
- Consumes: `core.move_branch`, `core.step_branch`, `core.Placement`, `core.Direction`, `MoveResult`, errors (Tasks 1–2).
- Produces:
  - `POST /branches/<id>/move`, form `placement` ∈ `above|below|tie`, `target` (int).
  - `POST /branches/<id>/step`, form `direction` ∈ `up|down|tie-up`.
  - Both answer `save_status.html`: 200 with `message` (or empty status when `None`), 422 with `error`.
  - SVG `g.branch` gains `data-row="{{ branch.row }}"`, `data-parent-id` (empty for the trunk) and `data-status="{{ branch.status.value }}"`. Task 5 relies on these. `PlacedBranch` needs a `parent_id` field for this (add it in `layout.py`).

- [ ] **Step 1: Write the failing tests**

- `TestMove.test_happy_path`: post with `HX-Request: true` → 200; core rows changed.
- `test_clamp_message`: child below parent → 200, body contains the clamp text.
- `test_move_target_missing_is_422`, `test_invalid_placement_is_422`, `test_target_not_int_is_422`, `test_done_is_422`, `test_trunk_is_422`.
- `test_move_pruned_is_404` (the moved branch hidden).
- `test_requires_htmx_header` → 403.
- `TestStep`: `test_up` (200, moved), `test_top_edge_message`, `test_invalid_direction_is_422`, `test_step_pruned_is_404`.
- `TestMoveButtons`: panel of a to-do branch contains three buttons posting to `/branches/<id>/step` with `up`, `down`, `tie-up`; panel of a done branch and of the trunk contains none.
- Update SVG snapshots (`poetry run pytest --snapshot-update tests/test_web.py -k TestTree`) once the new attributes are in, and check the diff shows only the added attributes.

- [ ] **Step 2: Run tests to verify they fail**

Run: `poetry run pytest tests/test_web.py -k "TestMove or TestStep" -v`
Expected: FAIL (404/405 on the new routes)

- [ ] **Step 3: Implement**

Routes reuse `require_shown_branch_and_field` for the moved branch (404 when not shown) and the field. Parse `placement`/`direction` with the enums and `target` with `int`; `ValueError` → 422 "invalid move". Core errors other than the moved branch not being shown → 422 with `str(error)`. `save_status.html` gets an optional `message` shown when no error. Buttons in `branch.html` (only when `branch.status.value != 'done' and branch.parent_id is not none`): `<button type="button" hx-post="/branches/{{ branch.id }}/step" hx-vals='{"direction": "up"}' hx-target="#save-status">Up</button>`, likewise `Down` (`down`) and `Tie with row above` (`tie-up`).

- [ ] **Step 4: Run tests to verify they pass**

Run: `poetry run pytest -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/saikei tests
git commit -m "feat: move branches from the web UI panel"
```

### Task 5: Drag in the tree

**Files:**
- Modify: `src/saikei/static/page.js`, `src/saikei/static/page.css`
- Test: `tests/test_web.py` (`TestDragScript`, string-level like `TestPageScript`)

**Interfaces:**
- Consumes: `data-row`, `data-parent-id`, `data-status` on `g.branch` (Task 4); `POST /branches/<id>/move` (Task 4); layout constants `ROW = 15`, row `r` centred at `y = 20 + r * 15 + 7.5` in SVG units (read row centres from the branches' `rect` positions instead of hard-coding).

- [ ] **Step 1: Write the failing test**

`TestDragScript.test_wired`: `page.js` contains `"pointerdown"`, `"/move"` and `"placement"`.

- [ ] **Step 2: Run it to verify it fails**

Run: `poetry run pytest tests/test_web.py -k TestDragScript -v`
Expected: FAIL

- [ ] **Step 3: Implement the drag**

Behaviour (all from the spec):
- `pointerdown` on a `g.branch` whose `data-status` is not `done` and that has a parent; drag starts after 4 px vertical movement (`setPointerCapture`); otherwise the click opens the panel as today. Suppress the click that follows a real drag.
- Drop spot from the pointer's SVG y: within ±4 units of a row centre → tie with that row; otherwise the gap → new row. Allowed spots: strictly above the parent's row and strictly below the lowest `done` row; outside that range the indicator sticks to the nearest allowed spot.
- Indicator: a highlight band across the tie row, or a 2 px line in the gap; the dragged branch's group follows the pointer vertically (`transform`).
- Escape or `pointercancel` cancels and restores. Dropping where the branch already is does nothing.
- On drop: `htmx.ajax("POST", "/branches/<id>/move", {values: {placement, target}, swap: "none"})` with `target` = any branch id in the chosen row (for a gap: `below` the row above it, or `above` the row below it).
- While dragging, cancel `htmx:beforeRequest` for `#tree` and remember it; after the drag ends, if one was held, `htmx.ajax("GET", "/tree", {target: "#tree", swap: "innerHTML"})`.
- Cursor `grab` / `grabbing` in `page.css` for draggable branches.

- [ ] **Step 4: Run tests and check manually**

Run: `poetry run pytest -v` → PASS. Then `poetry run bonsai ui` in a scratch project with ~10 branches, ties and one done branch, and check: click without moving opens the panel; drag onto a row ties; drag into a gap makes a new row; the indicator never goes below the parent or into the done rows; Escape cancels; a CLI `bonsai move` during a drag applies after the drop.

- [ ] **Step 5: Commit**

```bash
git add src/saikei/static tests/test_web.py
git commit -m "feat: drag branches to reprioritise in the tree"
```
