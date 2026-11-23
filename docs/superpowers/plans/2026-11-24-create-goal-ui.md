# Create Goal (UI) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A "New sub-goal…" field in the panel creates sub-goals: Enter opens the new goal, Shift+Enter stays and keeps adding.

**Architecture:** `POST /goals/<id>/children` in `web.py` calls `core.create_goal` and answers with a panel fragment (new goal or current goal); `goal.html` gets the field and a focus marker; `page.js` handles Enter/Shift+Enter and focuses the marked field after panel swaps.

**Tech Stack:** Python 3.14, Flask/Jinja, htmx 2, pytest, syrupy, pyright strict.

**Spec:** `docs/superpowers/specs/2026-11-24-create-goal-ui-design.md`

## Global Constraints

- Route: `POST /goals/<int:goal_id>/children`, form fields `title` (required) and `stay` (`"1"` = stay on the parent).
- Success: `200` with the panel fragment rendered from `goal.html`; `stay` → parent's panel with `focus="new-child"`, else new goal's panel with `focus="goal-text"`.
- Errors: invalid/empty title or done parent → `422` with `save_status.html` (target `#save-status` via `HX-Retarget`/`HX-Reswap` headers so the panel is not replaced); missing/hidden parent → `404`; missing `title` → `400`.
- Focus marker: the element to focus carries `data-autofocus`; `page.js` focuses it after a `#panel` swap.
- New-sub-goal field: `<input class="new-child-field" name="title" placeholder="New sub-goal…">`, not autosaving.
- Same request guard as Edit Goal (already applied to all non-GET requests).
- Import modules, not names; strict typing; test class per public function; arrange/act/assert.
- Before every commit: `poetry run ruff format && poetry run ruff check && poetry run pyright && poetry run pytest` all pass.

## Review Focus

- Shift+Enter three times → children listed in typed order, tree rows A, B, C top to bottom. Test in Task 1.
- 422 must not replace the panel (the user keeps their typed title). Test in Task 1 (`HX-Retarget: #save-status` header present).
- Creating under a goal below a pruned goal → 404. Test in Task 1.
- Enter in the new-sub-goal field must not also trigger the title field's autosave or a form submit/page reload (no `<form>` around the field). Covered by structural check in Task 1.
- Live reload pause: the create response itself replaces the panel even while focus is inside it (direct target, not SSE). Manual check.

---

### Task 1: Route, panel field, keys

**Files:**
- Modify: `src/aiprojman/web.py`, `src/aiprojman/templates/goal.html`, `src/aiprojman/static/page.js`, `src/aiprojman/static/page.css`
- Test: `tests/test_web.py`, `tests/__snapshots__/test_web.ambr`

**Interfaces:**
- Consumes: `core.create_goal(engine, parent_id, title, goal="") -> int`, `core.GoalDoneError`, `core.InvalidTitleError`, existing helpers in `create_app` (`require_shown_goal_and_field`), `goal.html`, `save_status.html`.
- Produces: the route; `goal.html` accepts an optional `focus` variable (`"goal-text"` | `"new-child"` | none).

- [ ] **Step 1: Failing tests** (`database` fixture: Root 1, A 2, B 3, C 4 under A; `HTMX` headers)

`class TestCreateChild`:
- `test_happy_path`: `POST /goals/2/children {title: "New"}` → 200; body has `data-goal-id="5"`, `value="New"`, and `data-autofocus` on the `goal-field` text area; `aiprojman`-level check via `core.get_goal(engine, 5).parent_id == 2`.
- `test_stay_on_parent`: `{title: "New", stay: "1"}` → 200; body has `data-goal-id="2"`, children list contains `New (#5)`, `data-autofocus` on the `new-child-field`.
- `test_typed_order`: three posts with `stay=1` (titles X, Y, Z) on goal 3 → `core.list_goals` order has X before Y before Z.
- `test_invalid_title`: `{title: ""}` → 422, body contains `must not be empty`, response header `HX-Retarget: #save-status`, no goal 5.
- `test_done_parent`: set goal 2 done → 422, message contains `is done`, no goal 5.
- `test_missing_parent` → 404; `test_hidden_below_pruned`: prune 2, post to 4 → 404; `test_missing_field` → 400; `test_refuses_requests_not_from_htmx` → 403.

`TestGoalPanel`: snapshot updated; `test_new_child_field`: body has `class="new-child-field"`, `hx-post="/goals/2/children"`, no `<form`.

`TestPageScript` / a new structural class: `page.js` contains `shiftKey`, `stay`, and `data-autofocus`.

- [ ] **Step 2: Run** `poetry run pytest tests/test_web.py -q` → FAIL.

- [ ] **Step 3: Implement**
  - Route as in Global Constraints; 422 responses set `HX-Retarget: #save-status` and `HX-Reswap: innerHTML`.
  - `goal.html`: the field below the children list with `hx-post="/goals/{id}/children"`, `hx-trigger="keydown[key=='Enter']"`, `hx-target="#panel"`, `hx-vals` filled by `page.js` (`stay` from `shiftKey`), or `hx-include` of a hidden input toggled by `page.js` — builder's choice; `data-autofocus` on the field named by `focus`.
  - `page.js`: on Enter in `.new-child-field`, set `stay` from `event.shiftKey` for that request (`htmx:configRequest` adding `parameters.stay`), prevent default; after a `#panel` swap focus `[data-autofocus]` (cursor at end).
  - CSS: field styled like the other panel fields.

- [ ] **Step 4: Run all checks; update and read snapshot; try it**
  `poetry run pytest --snapshot-update -q`, then `poetry run ruff format && poetry run ruff check && poetry run pyright && poetry run pytest -q` → all clean, all PASS. Manual: demo project, Enter and Shift+Enter in the field.

- [ ] **Step 5: Commit** `feat: create sub-goals from the panel`
