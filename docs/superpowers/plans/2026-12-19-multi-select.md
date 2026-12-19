# Multi-select Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Select several branches in the tree and drag them together to reprioritise or reparent.

**Architecture:** Core gets list versions of move and reparent, each one write session (one undo step); the single-branch functions delegate to them, so CLI and proposals stay as they are. The web move/reparent endpoints take extra selected ids. `page.js` keeps a selection set and drags the whole selection.

**Tech Stack:** Python, SQLAlchemy, Flask, htmx, plain JS, pytest + Playwright.

**Spec:** `docs/superpowers/specs/2026-12-19-multi-select-design.md`

## Global Constraints
- No new dependencies. No code comments written by the agent (user rule); keep existing ones accurate.
- `core.move_branch` / `core.reparent_branch` keep their signatures and behaviour (CLI, proposals and stored proposal steps call them).
- Run `uv run ruff format && uv run ruff check`, `uv run pyright`, `uv run pytest` before each commit.

## Review Focus
- A live tree refresh while branches are selected: selection survives for branches still shown and selectable; others drop out (Task 3 test).
- Shift range across a done sibling: the done one is skipped (Task 3 test).
- Cmd-click on the trunk, a done branch, or a proposal preview branch: no selection (Task 3 test).
- Dragging an unselected branch while a selection exists drags only that branch (Task 3 test).
- Drop target inside the selection, or under a selected branch's subtree: not offered / refused (Task 1, Task 3 tests).

---

### Task 1: Core list moves

**Files:**
- Modify: `src/saikei/core.py`
- Test: `tests/test_core.py`

**Interfaces:**
- Produces:
  - `move_branches(engine, branch_ids: Sequence[int], placement: Placement, target_id: int, *, with_descendants: bool = False) -> MoveResult`
  - `reparent_branches(engine, branch_ids: Sequence[int], parent_id: int, *, confirmed: str | None = None, with_descendants: bool = False) -> Reparent`
  - `Reparent.branch_ids: tuple[int, ...]` replaces `Reparent.branch_id`; summary `"#4, #5 now under #3; …"`.
  - `move_branch(...)` = `move_branches(engine, [branch_id], ...)`; `reparent_branch(...)` = `reparent_branches(engine, [branch_id], ...)`.

Rules:
- **Move:** validate every id as today (not found, pruned, trunk, done); `target_id` in `branch_ids` → `SameBranchMoveError`. Remove the selected branches from the rows; the block is their original rows in order (rows that only held others drop out, shared rows stay shared). Clamp: no higher than directly below the lowest done row; no lower than directly above the highest-row parent that is not itself selected (message names that parent). Generalise `_place(rows, block: list[list[Branch]], row, *, with_descendants)`: insert the block at `row`, lift descendants of block members (not in the block) as today. Single-branch move with an unchanged result must still behave exactly as now (existing tests).
- **Reparent:** skip ids whose ancestor is also in `branch_ids` (they travel with it). Process the rest top row first, each placed directly above the new parent, so they keep their order. One write session. `promoted`/`demoted` = union over the branches; `needs_confirm` and `token` as today over the combined result. Same errors as `reparent_branch`, checked for every id before anything changes. Already-under-parent ids are no-ops.
- Write session labels: `move #2, #3`, `reparent #2, #3 → #4`.

- [ ] **Step 1: Write failing tests** in new classes `TestMoveBranches` and `TestReparentBranches` (use `_plant`, `_rows`, `_parent` helpers):
  - `test_block_keeps_order_as_one_run`: rows `[["X"],["A"],["Y"],["B"],["Root"]]`, all under Root; `move_branches([A, B], BELOW, X)` → `[["X"],["A"],["B"],["Y"],["Root"]]`.
  - `test_clamped_above_lowest_outside_parent`: A under P; X, B, P, Y under Root; rows `[["A"],["X"],["B"],["P"],["Y"],["Root"]]`; `move_branches([A, B], ABOVE, Y)` → `[["X"],["A"],["B"],["P"],["Y"],["Root"]]`, `result.message == f"placed directly above parent #{P}"`.
  - `test_selected_descendant_stays_in_block`: C under A both selected; result keeps C above A, adjacent.
  - `test_target_in_selection_refused`: raises `SameBranchMoveError`, rows unchanged.
  - `test_one_undo_step`: after `move_branches`, `core.undo` restores the original rows.
  - `test_reparent_all_keep_order`: A, B under Root, target T; `reparent_branches([A, B], T)` → both parents T, rows `[..., ["A"], ["B"], ["T"], ...]`.
  - `test_reparent_skips_selected_descendant`: `[A, C]` (C under A) → A under T, C still under A.
  - `test_reparent_combined_confirm`: one doing branch in the selection → raises `ReparentConfirmationNeededError`, nothing changed; retry with `error.reparent.token` applies all.
  - `test_reparent_cycle_refused_for_any`: target under one selected branch → `ReparentCycleError`, nothing changed.
  - Update `test_moves_under_new_parent_directly_above_it` to `core.Reparent((ids["C"],), ids["B"], (), ())`.
- [ ] **Step 2:** `uv run pytest tests/test_core.py -k "MoveBranches or ReparentBranches" -n0` → FAIL (no attribute).
- [ ] **Step 3:** Implement per the rules; update `templates/move_confirm.html` and any `branch_id` reader of `Reparent` (`grep -rn "reparent.branch_id\|\.branch_id" src/saikei/templates src/saikei/proposals.py`).
- [ ] **Step 4:** `uv run pytest` → PASS (whole suite: proposals and CLI use the delegating functions).
- [ ] **Step 5:** Commit `feat(core): move and reparent several branches in one step`.

### Task 2: Web endpoints take the selection

**Files:**
- Modify: `src/saikei/web.py`, `src/saikei/templates/move_confirm.html`
- Test: `tests/test_web.py`

**Interfaces:**
- Consumes: `core.move_branches`, `core.reparent_branches`, `Reparent.branch_ids`.
- Produces: `POST /branches/<id>/move` and `POST /branches/<id>/parent` accept repeated form field `selected` (other branch ids). Branch ids = `[id, *selected]`, de-duplicated, order irrelevant (core orders by row). Each id must be shown (`require_shown_branch`, else 404); a non-integer → 422 `invalid move` / `invalid parent`. The confirm box posts the same `selected` values back.

- [ ] **Step 1: Write failing tests**: `test_move_with_selected` (posts `placement`, `target`, `selected=3` for branch 2 → 200, both moved as one run); `test_reparent_with_selected` (branch 3 + `selected=…` onto a target → both re-parented); `test_reparent_selected_confirm_round_trip` (409 body contains every selected id in hx-vals; posting them with the token → 200); `test_selected_not_shown_404`.
- [ ] **Step 2:** run them → FAIL.
- [ ] **Step 3:** Implement; `form.getlist("selected")`.
- [ ] **Step 4:** `uv run pytest tests/test_web.py` → PASS.
- [ ] **Step 5:** Commit `feat(web): move and reparent endpoints take selected branches`.

### Task 3: Selection and group drag in the page

**Files:**
- Modify: `src/saikei/static/page.js`, `src/saikei/static/page.css`
- Test: `tests/test_browser.py`

**Interfaces:**
- Consumes: the `selected` form field from Task 2.
- Produces: class `multi-selected` on selected `.branch-tree .branch` elements (distinct from `selected`, the panel's open branch).

Behaviour:
- Selectable: non-done, has `data-parent-id`, not inside `.preview`.
- Cmd/ctrl-click: toggle; anchor = clicked; panel does not open (capture-phase click handler, `preventDefault` + `stopImmediatePropagation`).
- Shift-click: if clicked shares `data-parent-id` with the anchor, add every selectable sibling whose `data-row` lies between the two (inclusive, anchor included); otherwise add only the clicked branch. Anchor unchanged. Panel does not open.
- Plain click: clear selection, anchor = clicked, panel opens as today.
- Escape (no drag running): clear selection; existing panel Escape behaviour unchanged.
- After every `#tree` swap: re-apply `multi-selected`, drop ids no longer present or no longer selectable.
- Drag: if the pressed branch is in a selection of 2+, the group is the selection, else just that branch. All group members slide (their open descendants too while shift). Drop spots: `others` exclude group ids; spots allowed up to the highest-row parent outside the group; `unchanged` only for single drags. Reparent targets exclude every member's subtree, done branches, and a branch that is already the parent of every member. The POST adds `selected` = group ids other than the pressed one. Selection is kept after the drop.
- CSS: `multi-selected` outline in `var(--doing)` 1px, distinct from `.selected` and `.reparent-target`.

- [ ] **Step 1: Write failing tests** (fixture: Root 1; A 2, B 3; C 4 under A; use `make_project` for wider trees):
  - `test_cmd_click_selects_without_panel`: `click(modifiers=["ControlOrMeta"])` on A and B → both have class `multi-selected`; `#panel` is empty.
  - `test_shift_click_selects_sibling_range`: tree Root with siblings S1..S4 in separate rows; click S1, shift-click S4 → S1..S4 selected; a done sibling in between is not.
  - `test_shift_click_non_sibling_adds_one`: click A, shift-click C → A and C selected, nothing else.
  - `test_plain_click_clears_selection`: after cmd-clicking A, B, plain click on C → no `multi-selected`, panel shows C.
  - `test_escape_clears_selection`.
  - `test_trunk_and_done_not_selectable`.
  - `test_selection_survives_tree_refresh`: select A, B; trigger a refresh (`htmx.ajax('GET','/tree',…)`) → still selected; prune B via core and refresh → only A.
  - `test_drag_selection_reprioritises`: select two siblings, drag one to a row gap → both in adjacent rows at the spot, order kept (check `data-row`).
  - `test_drag_selection_reparents`: select A and B in a tree with a third target T; drag A onto T → both `data-parent-id` = T.
  - `test_drag_unselected_moves_only_it`: with A, B selected, drag C → only C's move request, no `selected` in its body.
- [ ] **Step 2:** `uv run pytest tests/test_browser.py -k "select" -n0` → FAIL.
- [ ] **Step 3:** Implement; update the comment block at the top of `page.js` and the drag comment to describe the selection (existing comments, so keep them accurate).
- [ ] **Step 4:** `uv run pytest` → PASS (incl. all existing drag tests).
- [ ] **Step 5:** Commit `feat(web): select several branches and drag them together`.
