# Highlight proposed changes Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** While a proposal is pending, the UI tree shows the tree after Accept, with new, moved, changed and pruned branches marked; the preview is read-only.

**Architecture:** `proposals.preview` replays a pending proposal in a `db.batch` that rolls back, reads the tree before and after in that one session, and returns `layout.Node`s carrying a `layout.Mark`. `web.render_context` lays out the preview instead of the tree when a proposal is pending; the template and `page.js` make it read-only.

**Tech Stack:** Python, SQLAlchemy, Flask/Jinja, htmx, plain JS/CSS, pytest + Playwright.

**Spec:** `docs/superpowers/specs/2026-12-18-highlight-proposals-design.md`

## Global Constraints

- No code comments added by the agent (rules/general.md); docstrings follow the existing style.
- No new dependencies.
- Do not bump the version in `pyproject.toml` (release waits for #139).
- `uv run ruff format && uv run ruff check`, `uv run pyright`, `uv run pytest` pass after each task.
- Clarification of the spec: **new** = not visible in the tree before (so a restored branch is new), not "id did not exist".

## Review Focus

- Proposal whose replay fails (tree changed since commit): preview is `None`, normal tree shows, nothing written. Test in Task 2.
- Preview must leave the database unchanged, including `sqlite_sequence` (new ids). Test in Task 2.
- Prune with sub-branches: every sub-branch is shown and marked pruned. Test in Task 2.
- Status cascade (setting a leaf doing makes its parent doing): parent marked changed. Test in Task 2.
- Dragging a branch in the preview, or dragging a compost branch onto it, does nothing. Test in Task 3.

---

### Task 1: Mark on layout nodes, session-based tree read

**Files:**
- Modify: `src/saikei/layout.py`, `src/saikei/core.py`
- Test: `tests/test_layout.py`, `tests/test_core.py` (whichever holds `tree_nodes` tests)

**Interfaces:**
- Produces:
  - `layout.Mark(enum.StrEnum)`: `NEW = "new"`, `MOVED = "moved"`, `CHANGED = "changed"`, `PRUNED = "pruned"`.
  - `layout.Node.mark: Mark | None = None` and `layout.PlacedBranch.mark: Mark | None = None`, copied through by `layout_tree`.
  - `core.layout_nodes(session: sqlalchemy.orm.Session, *, include: collections.abc.Set[int] = frozenset()) -> list[layout.Node]`: today's body of `tree_nodes` on the given session; ids in `include` are kept even if pruned or below a pruned branch; order `(rank, id)` as `_visible`.
  - `core.tree_nodes(engine)` unchanged in behaviour: opens a session and calls `layout_nodes`.

- [ ] **Step 1: Failing tests**
  - `test_layout_keeps_mark`: `layout_tree([Node(1, None, "R", TODO, 0), Node(2, 1, "A", TODO, 1, mark=Mark.NEW)])` → placed branch 2 has `mark is Mark.NEW`, branch 1 `mark is None`.
  - `test_layout_nodes_include_pruned`: in the `database` fixture tree prune #2 (A, with C #4 under it); `layout_nodes(session)` ids are `{1, 3}`; `layout_nodes(session, include={2, 4})` ids are `{1, 2, 3, 4}`.
- [ ] **Step 2: Run, expect FAIL** (`uv run pytest -k "keeps_mark or include_pruned" -n0`)
- [ ] **Step 3: Implement** as in Interfaces. `include` is applied after `_visible`: add the branches in `include` that `_visible` dropped, then sort by `(rank, id)`.
- [ ] **Step 4: Run full suite, expect PASS**
- [ ] **Step 5: Commit** `feat: layout nodes carry a mark; tree read on a session`

### Task 2: `proposals.preview`

**Files:**
- Modify: `src/saikei/proposals.py`
- Test: `tests/test_proposals.py`

**Interfaces:**
- Consumes: `core.layout_nodes`, `layout.Mark`, existing `_replay`, `fingerprint`, `Step`, `db.batch`.
- Produces: `proposals.preview(engine: sqlalchemy.Engine, proposal: models.Proposal) -> list[layout.Node] | None`.

Algorithm (one `db.batch(engine, None)`, never committed):
1. If `proposal.fingerprint != fingerprint(session)` → return `None`.
2. `before_nodes = core.layout_nodes(session)`; `before = {id: (parent_id, title, goal, details, status, estimate)}` from a Core `select` on the branch table.
3. `_replay(engine, session, steps, new_tokens=False)`; `ReplayError` → `None`.
4. `session.expire_all()`; `after_rows` as in 2; `visible_after = {n.id for n in core.layout_nodes(session)}`; `pruned = {n.id for n in before_nodes} - visible_after`; `nodes = core.layout_nodes(session, include=pruned)`.
5. Mark each node, first match wins: id in `pruned` → PRUNED; id not visible before → NEW; parent changed or id is the `branch_id` of a `move_branch` step → MOVED; any other tracked column changed → CHANGED; else `None`. Return `dataclasses.replace(node, mark=...)` list.

- [ ] **Step 1: Failing tests** (use `_insert_pending` to make the proposal; `models.Proposal` loaded with `_proposal`). Assert `{n.id: n.mark for n in preview(...)}`:
  - `test_preview_new`: `create_branch` under #2 → new id (next id, 5) is NEW, others `None`.
  - `test_preview_moved_reparent`: `reparent_branch` #4 under #3 → #4 MOVED.
  - `test_preview_moved_rank`: `move_branch` #3 above #2 → #3 MOVED, #2 `None`.
  - `test_preview_changed_title`: `edit_title` #2 → #2 CHANGED.
  - `test_preview_status_cascade`: `set_status` #4 doing → #4 and #2 CHANGED.
  - `test_preview_pruned_with_sub_branches`: `prune_branch` #2 (with the token from a dry run, as in `test_prune_round_trip`) → #2 and #4 present and PRUNED.
  - `test_preview_restored_is_new`: prune #3 directly, then proposal `restore_branch` #3 under #1 → #3 NEW.
  - `test_preview_changes_nothing`: after any preview, `fingerprint` and `_change_count` are unchanged.
  - `test_preview_none_when_tree_changed`: insert pending, then `core.edit_title` directly → `preview` is `None`.
- [ ] **Step 2: Run, expect FAIL**
- [ ] **Step 3: Implement `preview`** per the algorithm.
- [ ] **Step 4: Run full suite, expect PASS**
- [ ] **Step 5: Commit** `feat: preview of a pending proposal with marked branches`

### Task 3: Read-only preview in the UI

**Files:**
- Modify: `src/saikei/web.py`, `src/saikei/templates/_tree.html`, `src/saikei/templates/proposals.html`, `src/saikei/static/page.js`, `src/saikei/static/page.css`
- Test: `tests/test_browser.py`, `tests/test_web.py`

**Interfaces:**
- Consumes: `proposals.preview`, `proposals.pending`, `PlacedBranch.mark`.
- Produces: `render_context()["preview"]: bool`; `branch_tree(tree, compost=false, preview=false)` macro.

Behaviour:
- `render_context`: for the first pending proposal, `nodes = proposals.preview(engine, proposal)`; if not `None`, lay out those nodes and set `preview=True`; else today's tree.
- `_tree.html`: with `preview`, the container gets class `preview` and `aria-label="Branch tree after the proposal"`; each branch gets class `mark-<mark>` and, inside the label, `<span class="visually-hidden">(<mark>)</span>`; NEW branches render without `hx-get` and without `href`, so clicking opens nothing.
- `proposals.html`: below the summaries, a legend `<ul class="proposal-legend">` with one item per mark (`New`, `Moved`, `Changed`, `Pruned`), each with its swatch class.
- `page.js`: both `pointerdown` drag handlers return when the tree is `.branch-tree.preview` (branch drag: `g.closest(".preview")`; compost drag: `document.querySelector(".branch-tree.preview")`).
- `page.css`: outline colour per `mark-*` (and matching legend swatch); `mark-pruned` at reduced opacity with line-through title. Add `.visually-hidden` if not present.

- [ ] **Step 1: Failing tests**
  - `test_web.py::test_tree_shows_preview_marks`: pending `edit_title` #2 (via `_insert_pending`-style helper) → `GET /tree` contains `class="ref branch mark-changed` on #2's link and `branch-tree preview`.
  - `test_browser.py::test_proposal_preview_marks`: `_Waiting(database, ("create_branch", {"parent_id": 2, "title": "N"}), ("edit_title", {"branch_id": 3, "title": "X"}))` → tree `Branch tree after the proposal` visible; branch #5 has text `(new)`, #3 `(changed)`; legend shows `New`; Accept → marks gone (`.mark-new` count 0) and the label "Branch tree" is back.
  - `test_browser.py::test_proposal_preview_no_drag`: pending rename of #2; drag #3 onto #2's row as the existing drag tests do; after release `waiting` proposal still pending (form still visible) and #3's `data-row` unchanged.
- [ ] **Step 2: Run, expect FAIL**
- [ ] **Step 3: Implement** per Behaviour.
- [ ] **Step 4: Run full suite + ruff + pyright, expect PASS**; screenshot via a scratch test to check the look.
- [ ] **Step 5: Commit** `feat: tree shows a pending proposal's result, read-only`
