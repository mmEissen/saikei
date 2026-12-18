# Remove Tied Ranking Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every visible branch has its own row: no way to create a tie, old ties split once.

**Architecture:** A migration renumbers ranks densely by (rank, id). Core drops `Placement.TIE` and the tie path of `_place`; CLI, web drag and layout drop their tie code.

**Tech Stack:** Python, SQLAlchemy/alembic (SQLite), click, Flask, vanilla JS, pytest/playwright.

**Spec:** docs/superpowers/specs/2026-12-18-remove-tied-ranking-design.md

## Global Constraints
- Migration rev `0019`, down_revision `0018`; it changes rows, so it runs `DELETE FROM change`.
- No unique constraint on `branch.rank`.
- No code comments added by the agent (user rule).
- Version stays 0.8.0 (unreleased).

## Review Focus
- A stored proposal (any status) with a `tie` move still renders its summary ("into the row of"), and replaying it fails as a ReplayError, not a crash. Test in Task 2.
- A project with tied visible branches opens after upgrade with distinct ranks in the old order. Test in Task 1.
- Dragging a branch onto a row's centre in the web UI now lands in the nearest gap, not in that row. Test in Task 3.

---

### Task 1: Migration splits ties

**Files:**
- Create: `src/saikei/migrations/versions/0019_no_ties.py`
- Test: `tests/test_db.py` (or wherever migrations are tested; follow the existing pattern for 0005/0017)

- [ ] **Step 1: Failing test** `test_upgrade_splits_ties`: build a DB at rev 0018 with branches Root(rank 0), A(rank -1, id 2), B(rank -1, id 3), C(rank -2, id 4) and one `change` row; upgrade to head. Assert ranks ordered by rank give ids `[4, 2, 3, 1]` and all four ranks distinct; assert `change` is empty.
- [ ] **Step 2: Run** `uv run pytest tests/test_db.py -k splits_ties` → FAIL (no 0019).
- [ ] **Step 3: Implement** `upgrade()`: `UPDATE branch SET rank = (SELECT n FROM (SELECT id, ROW_NUMBER() OVER (ORDER BY rank, id) - 1 AS n FROM branch) r WHERE r.id = branch.id)`, then `DELETE FROM change`. `downgrade()`: pass (data only).
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat(db): migration splits tied ranks`.

### Task 2: Core and CLI without ties

**Files:**
- Modify: `src/saikei/core.py` (`Placement`, `move_branch`, `_place`, `create_branch` docstring, `BranchView` docstring), `src/saikei/models.py` (rank docstring), `src/saikei/cli.py` (`move`, `list_` help), `src/saikei/proposals.py`
- Test: `tests/test_core.py`, `tests/test_cli.py`, `tests/test_proposals.py`

**Interfaces:**
- Produces: `core.Placement` = {ABOVE, BELOW}; `core._place(rows, branch, row, *, with_descendants=False)` (no `tie`).

- [ ] **Step 1: Failing tests**
  - `test_cli.py::test_no_tie_option`: `bonsai move 3 --tie 2` → exit 2, "No such option '--tie'".
  - `test_proposals.py::test_old_tie_step_fails_replay`: insert a pending/draft proposal whose operation is `move_branch` with `placement="tie"`; its summary contains "into the row of"; replay (accept) gives a ReplayError path (proposal not applied, no exception escapes).
- [ ] **Step 2: Run** → first FAILS (option exists); second may already pass, keep it as a guard.
- [ ] **Step 3: Implement**: remove `Placement.TIE`, the `tie` branches in `move_branch` clamps and `_place`, `--tie` option and its usage error text (`give exactly one of --above, --below`), "tied" wording in docstrings/help. Keep `"tie": "into the row of"` in `_move_summary` for stored proposals (`core.Placement("tie")` raising ValueError inside replay gives ReplayError).
- [ ] **Step 4: Delete tie tests**: `test_core.py` `test_keeps_ties`, `test_dense_rank_for_ties`, tie params in move parametrizations, `test_leaving_tie_keeps_row_mates`, `test_lift_keeps_ties`, tie-based setups (rewrite setups that used `Placement.TIE` only to arrange data, by setting ranks directly or using above/below), `test_tie_just_below_done_is_not_clamped`, `test_leaves_unrelated_tie`, `test_keeps_order_and_ties` (keep the order part), `test_tie_counts_as_top`, `test_done_leaves_tie`; `test_cli.py` tie params.
- [ ] **Step 5: Run** `uv run pytest tests/test_core.py tests/test_cli.py tests/test_proposals.py` → PASS; `uv run pyright` clean.
- [ ] **Step 6: Commit** `feat!: remove tied ranking from core and CLI`.

### Task 3: Web drag and layout without ties

**Files:**
- Modify: `src/saikei/static/page.js` (`dropSpots`, drag comment), `src/saikei/layout.py` (`_edges`, `_tie_rise_x`, `_tie_kink`, `TIE_RISE_OFFSET`)
- Test: `tests/test_browser.py`, `tests/test_layout.py`, `tests/test_web.py` (+ snapshots)

- [ ] **Step 1: Failing test** `test_browser.py::test_drag_onto_row_makes_new_row` (replaces `test_drag_next_to_node_still_ties`): drag #3 to the left of #2's row centre; assert #3's `data-row` differs from #2's and parent stays 1.
- [ ] **Step 2: Run** → FAIL (still ties).
- [ ] **Step 3: Implement**: drop the row ("tie") spots in `dropSpots`; `_edges` draws every child with the single-child path (no fork); delete tie helpers/constant.
- [ ] **Step 4: Delete tie tests** in `test_layout.py` (`test_ties_share_a_row`, `test_tied_siblings_enter_from_below`, `test_tie_across_parents_spaced`, tie branch of the property test) and `test_web.py::test_ties` with its snapshot (`uv run pytest --snapshot-update` only for removed snapshots; check the diff).
- [ ] **Step 5: Run** full `uv run pytest`, `uv run ruff format && uv run ruff check`, `uv run pyright` → green.
- [ ] **Step 6: Commit** `feat(web): drag and tree drawing without ties`.
