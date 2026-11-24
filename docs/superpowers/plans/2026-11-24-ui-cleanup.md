# UI Cleanup Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Remove the panel's priority buttons and turn Children into a list ending in "+ Add child", which opens the new sub-branch field.

**Architecture:** Template change in `branch.html`, a small toggle in `page.js`, CSS in `page.css`. The step feature (route, core function, enum, tests) goes away with its only caller.

**Tech Stack:** Flask + Jinja, htmx, plain JS, pytest + syrupy snapshots.

**Spec:** `docs/superpowers/specs/2026-11-24-ui-cleanup-design.md`

## Global Constraints

- Hint copy, exact: `<kbd>↵</kbd> edit goal · <kbd>⇧</kbd><kbd>↵</kbd> add another` (U+21B5, U+21E7).
- Button copy, exact: `+ Add child`.
- Enter / Shift+Enter server behaviour unchanged (`create_child` in `web.py`).
- Commands: `poetry run pytest`, `poetry run ruff format && poetry run ruff check`, `poetry run pyright`.

## Review Focus

- Shift+Enter re-render: the field must come back open and focused, not the button.
- Blur with typed text keeps the field open; text survives (catch-up reload already waits on non-empty `.new-child-field`).
- Escape in an empty field returns to "+ Add child" (existing Escape handler blurs; the blur closes it).
- Done branch: no "+ Add child"; with no children, "–" stays.
- Live reload of the panel while the button is shown must not leave the field open.

---

### Task 1: Remove priority buttons and the step feature

**Files:**
- Modify: `src/saikei/templates/branch.html` (delete the `move-buttons` block)
- Modify: `src/saikei/web.py` (delete `step` route)
- Modify: `src/saikei/core.py` (delete `Direction`, `step_branch`; keep `_descendant_ids`, other callers use it)
- Modify: `src/saikei/static/page.css` (delete `.move-buttons` rules)
- Test: `tests/test_web.py` (delete `TestStep`; replace `TestMoveButtons`), `tests/test_core.py` (delete `TestStepBranch`, `TestStepBranchSkipsOwnDescendants`), `tests/__snapshots__/test_web.ambr`

**Interfaces:** Produces nothing new.

- [ ] **Step 1: Replace `TestMoveButtons` with a test that the panel has no priority buttons**

```python
class TestNoPriorityButtons:
    def test_happy_path(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()
        body = client.get("/branches/3").get_data(as_text=True)
        assert "/step" not in body
        assert "move-buttons" not in body

    def test_step_route_gone(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()
        response = client.post("/branches/3/step", data={"direction": "up"}, headers=HTMX)
        assert response.status_code == 404
```

Delete `TestStep` (web) and both step classes in `test_core.py`.

- [ ] **Step 2: Run, expect FAIL** — `poetry run pytest tests/test_web.py -k NoPriorityButtons`
- [ ] **Step 3: Delete the template block, route, `Direction`, `step_branch`, CSS**
- [ ] **Step 4: Update snapshot and run all checks** — `poetry run pytest --snapshot-update && poetry run pytest && poetry run ruff format && poetry run ruff check && poetry run pyright`; snapshot diff must only drop the `move-buttons` div.
- [ ] **Step 5: Commit** — `refactor: remove priority buttons; dragging reprioritises`

### Task 2: Children list with "+ Add child"

**Files:**
- Modify: `src/saikei/templates/branch.html` (Children `<dd>`; remove the standalone `new-child-field` input)
- Modify: `src/saikei/static/page.js`, `src/saikei/static/page.css`
- Test: `tests/test_web.py` (`TestNewChildField`), snapshot

**Interfaces:**
- Markup (JS and tests rely on these names):

```html
<dd class="children">
  <div><a …>Child (#4)</a></div>            <!-- one per child, via branch_link -->
  <button type="button" class="add-child"[ hidden]>+ Add child</button>
  <div class="new-child"[ hidden]>
    <input class="new-child-field" name="title" placeholder="New sub-branch title"
           aria-label="New sub-branch" aria-describedby="new-child-hints" autocomplete="off"
           hx-post="/branches/ID/children" hx-trigger="keydown[key=='Enter']" hx-target="#panel"
           [data-autofocus]>
    <p class="key-hints" id="new-child-hints"><kbd>↵</kbd> edit goal · <kbd>⇧</kbd><kbd>↵</kbd> add another</p>
  </div>
</dd>
```

- `focus == 'new-child'`: button `hidden`, `.new-child` shown, field `data-autofocus`. Otherwise the reverse.
- Done branch: neither button nor field; `–` if no children.

- [ ] **Step 1: Write failing tests in `TestNewChildField`**

```python
def test_happy_path(self, database):          # GET /branches/2
    assert '<button type="button" class="add-child">+ Add child</button>' in body
    assert '<div class="new-child" hidden>' in body
    assert 'hx-post="/branches/2/children"' in body
    assert "<kbd>↵</kbd> edit goal · <kbd>⇧</kbd><kbd>↵</kbd> add another" in body
    for needle in ("shiftKey", "stay", "data-autofocus", ".add-child"):
        assert needle in script

def test_open_after_stay(self, database):     # POST children with stay=1
    assert 'class="add-child" hidden' in body
    assert '<div class="new-child">' in body

def test_no_children(self, database):         # leaf todo branch
    assert "–" not in children_dd and "+ Add child" in body

def test_done_branch(self, database):         # _set(..., status=DONE), leaf
    assert "add-child" not in body and "new-child-field" not in body
```

Use existing fixtures/helpers (`_set`, `HTMX`) and the tree in `conftest.py` to choose ids; `children_dd` is the text between `<dt>Children</dt>` and `</dd>`.

- [ ] **Step 2: Run, expect FAIL** — `poetry run pytest tests/test_web.py -k NewChildField`
- [ ] **Step 3: Template** — markup above.
- [ ] **Step 4: `page.js`**
  - click on `.add-child`: hide it, unhide its `.new-child`, focus `.new-child-field`.
  - `focusout` on `.new-child-field` with empty trimmed value and the panel still containing it: hide `.new-child`, unhide `.add-child`. (Escape already blurs fields, so this covers Escape.)
  - Update the file's header comment.
- [ ] **Step 5: `page.css`** — `.children > div` block lines; `.add-child` as a muted text button (no border, `var(--muted)`, hover `var(--fg)`, `font: inherit`, padding 0); `.key-hints` `.75rem` muted, margin `2px 0 0`; `kbd` small rounded border `var(--line)`, padding `0 4px`. Drop `margin-top` from `.new-child-field`.
- [ ] **Step 6: Snapshot + all checks** — as Task 1 Step 4.
- [ ] **Step 7: Manual check in browser** (`bonsai ui`): add child, Enter, Shift+Enter, Escape empty, blur with text, done branch.
- [ ] **Step 8: Commit** — `feat: children list with add-child button and key hints`
