# UI Details View Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Clicking a goal in the tree opens a side panel with its details and rendered root goal text; the panel stays live.

**Architecture:** `core.get_goal` gains child titles; `web.py` serves `GET /goals/<id>` as an HTML fragment rendered from a template; the tree's goals get htmx attributes; `page.js` handles selection, Escape, the URL hash and closing on 404.

**Tech Stack:** Python 3.14, Flask/Jinja, markdown, htmx 2, pytest, syrupy, pyright strict.

**Spec:** `docs/superpowers/specs/2026-11-23-ui-details-view-design.md`

## Global Constraints

- Panel target element id: `panel`; goal groups in the SVG: `<g class="goal" data-goal-id="ID" hx-get="/goals/ID" hx-target="#panel" tabindex="0" role="button">`.
- `/goals/<id>` 404 unless the goal is in `core.tree_nodes(engine)`.
- Goal text: `html.escape` first, then `markdown.markdown`; empty → `(none)`.
- URL hash format `#goal-<id>`.
- Import modules, not names; strict typing; test class per public function; arrange/act/assert.
- Before every commit: `poetry run ruff format && poetry run ruff check && poetry run pyright && poetry run pytest` all pass.

## Review Focus

- Goal text with `<script>` or `<img onerror=…>` → shown as text, never as HTML. Test in Task 2.
- Goal below a pruned goal (itself not pruned) → 404, so an open panel closes. Test in Task 2.
- Live tree swap while a goal is selected → outline re-applied (structural check of `page.js` handling `htmx:afterSwap` for `#tree`). Task 2.
- Non-numeric `/goals/abc` → 404 (Flask int converter). Test in Task 2.
- Markdown links in goal text keep working (`[x](https://e.org)` → `<a href="https://e.org">`). Test in Task 2.

---

### Task 1: Child titles in `get_goal`

**Files:**
- Modify: `src/aiprojman/core.py`, `src/aiprojman/cli.py` (`_format_goal`)
- Test: `tests/test_core.py`

**Interfaces:**
- Produces: `@dataclasses.dataclass(frozen=True) class core.GoalRef`: `id: int`, `title: str`; `GoalDetails.children: tuple[core.GoalRef, ...]`.

- [ ] **Step 1: Update the tests**: in `TestGetGoal`, `children == ()` stays; `test_root_with_children` expects `(core.GoalRef(A, "A"), core.GoalRef(B, "B"))`; `test_leaves_out_pruned_children` expects `(core.GoalRef(B, "B"),)`. CLI `TestShow` stays unchanged (it pins that `show` still prints `#2, #3`).
- [ ] **Step 2: Run** `poetry run pytest tests/test_core.py -q` → FAIL (`GoalRef` missing).
- [ ] **Step 3: Implement** `GoalRef`, select child id and title in `get_goal`; `_format_goal` prints `#{child.id}`.
- [ ] **Step 4: Run** `poetry run pytest -q` → all PASS.
- [ ] **Step 5: Commit** `git commit -m "refactor: carry child titles in goal details"`

### Task 2: Panel, clickable tree, page wiring

**Files:**
- Modify: `src/aiprojman/web.py`, `src/aiprojman/templates/tree.svg`, `src/aiprojman/templates/index.html`, `src/aiprojman/static/page.css`, `src/aiprojman/static/page.js`
- Create: `src/aiprojman/templates/goal.html`
- Test: `tests/test_web.py`, snapshots

**Interfaces:**
- Consumes: `core.get_goal`, `core.GoalDetails`, `core.GoalRef`, `core.tree_nodes`.
- Produces: `GET /goals/<int:goal_id>`; `web.render_goal_text(text: str) -> markupsafe.Markup`.

- [ ] **Step 1: Write the failing tests**

`class TestRenderGoalText`: `"*hi*"` → contains `<em>hi</em>`; `"<script>x</script>"` → contains `&lt;script&gt;` and no `<script`; `"[x](https://e.org)"` → contains `<a href="https://e.org">x</a>`; `""` → `"(none)"`.

`class TestGoalPanel` (fixture `database` from the existing tests: Root 1, A 2, B 3, C 4 under A; set A's goal text via `_set`):
- `test_happy_path`: `/goals/2` 200, body equals snapshot (default syrupy `snapshot`).
- `test_links`: body contains `hx-get="/goals/1"` (parent) and `hx-get="/goals/4"` (child) and `A (#2)`.
- `test_missing`: `/goals/99` → 404; `/goals/abc` → 404.
- `test_hidden_below_pruned`: prune 2 → `/goals/4` → 404.

`TestTree` additions: `test_goals_are_clickable` → for every goal id, `data-goal-id="ID"` and `hx-get="/goals/ID"` and `tabindex="0"` in the SVG. Snapshots updated (`--snapshot-update`, then look at them).

`TestPageScript` additions: page contains `id="panel"` inside the element with `sse-connect`; `page.js` contains `#goal-`, `Escape`, `htmx:responseError` and `selected`.

- [ ] **Step 2: Run** `poetry run pytest tests/test_web.py -q` → FAIL.

- [ ] **Step 3: Implement**

Panel template with close button (`data-close-panel`), status, parent/children links (`hx-get`, `hx-target="#panel"`, `href="#goal-ID"`), "Root goal" section via `render_goal_text`. Panel element in `index.html`: `<aside id="panel" hx-trigger="sse:tree-changed" ...>` placed inside the SSE container; its `hx-get` is set by `page.js` to the open goal's URL so live reloads fetch the right goal (or the panel fragment carries `hx-get` on an inner wrapper with `hx-trigger="sse:tree-changed"` and `hx-target="#panel"`, builder's choice). `page.js`: open from hash on load; on panel swap set `location.hash`, mark `selected` on the matching `g.goal`; after `#tree` swaps re-mark `selected`; Escape and × clear the panel and hash; `htmx:responseError` from a panel request clears the panel. CSS: grid with tree and panel; panel hidden when empty; overlay below 800 px; `.goal-tree g.selected rect { stroke: var(--fg); }` and pointer cursor on goals.

- [ ] **Step 4: Run all checks; update and look at snapshots; try it**

Run: `poetry run pytest --snapshot-update -q`, then `poetry run ruff format && poetry run ruff check && poetry run pyright && poetry run pytest -q` → all clean, all PASS. Render the tree snapshots to PNG and compare with before (only cursor/attributes change, no visual change).
Manual: demo project, `aiprojman ui`, click goals, follow links, Escape, reload with hash, change the open goal via CLI → panel updates.

- [ ] **Step 5: Commit** `git commit -m "feat: open goal details in a side panel"`
