# Status Dropdown Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the panel's status pills with a status-square dropdown in the header, and move prune to the panel's bottom right.

**Architecture:** Server-rendered Jinja panel (`branch.html`) with htmx. The square is a `<button popovertarget>`. The menu is a native `popover` div whose items are `hx-post` buttons to the existing `/branches/ID/status` route. `page.js` places the menu, handles arrow keys and focus, and keeps the panel's Escape handler out of the way.

**Tech Stack:** Flask + Jinja, htmx, vanilla JS, pytest + syrupy.

**Spec:** `docs/superpowers/specs/2026-11-24-status-dropdown-design.md`

## Global Constraints
- No server or route changes. Status POST body stays `{"status": "<value>"}` via `hx-vals`, target `#panel`.
- Confirm boxes stay directly below the header.
- Prune is rendered only when `branch.parent` is set.
- Square classes stay `square n-<status>` (shared with `_label.html`).

## Review Focus
- Escape while the menu is open: closes the menu only, not the panel (Task 2, script test).
- Opening the menu focuses the current status item, not the first one (Task 2, script test).
- SSE refresh while the menu is open: the panel must not reload under it. Covered already, because the menu is inside `.branch-panel` and focus is in it.
- Done branch: the header square shows `n-done` and the menu still offers todo/doing (Task 1 test).
- Trunk: dropdown shown, no prune button (Task 1 test).

---

### Task 1: Dropdown and prune markup + CSS

**Files:**
- Modify: `src/saikei/templates/branch.html:14-24` (header and status row)
- Modify: `src/saikei/static/page.css:53-62` (`.status-buttons` rules), `:118` (`.save-status`)
- Test: `tests/test_web.py` (`TestStatusButtons`, `TestPrunePill`, snapshot `TestBranchPanel::test_happy_path`)

**Interfaces:**
- Produces markup used by Task 2:
  - trigger: `<button type="button" class="status-trigger" popovertarget="status-menu" aria-haspopup="menu" aria-label="Status: {{ status }}"><span class="square n-{{ status }}"></span></button>`, the first child of `<header>`
  - menu: `<div id="status-menu" class="status-menu" popover role="menu" aria-label="Status">` containing three `<button type="button" role="menuitemradio" aria-checked="true|false" hx-post="/branches/ID/status" hx-vals='{"status": "VALUE"}' hx-target="#panel"><span class="square n-VALUE"></span>VALUE</button>`
  - footer: `<div class="panel-footer">` wrapping `<p id="save-status" …>` and, for non-trunk branches, `<button type="button" class="prune" hx-post="/branches/ID/prune" hx-target="#panel">✂ prune</button>`

- [ ] **Step 1: Replace `TestStatusButtons` and `TestPrunePill` with failing tests**

```python
class TestStatusMenu:
    def test_happy_path(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        body = client.get("/branches/3").get_data(as_text=True)

        header = body.split("<header", 1)[1].split("</header>", 1)[0]
        assert 'popovertarget="status-menu"' in header
        assert '<span class="square n-todo"></span>' in header
        assert 'aria-label="Status: todo"' in header
        menu = body.split('id="status-menu"', 1)[1].split("</div>", 1)[0]
        assert menu.count('hx-post="/branches/3/status"') == 3
        assert menu.count('role="menuitemradio"') == 3
        assert menu.count('aria-checked="true"') == 1
        for status in ("todo", "doing", "done"):
            assert f'"status": "{status}"' in menu
        assert "status-buttons" not in body
        assert "aria-pressed" not in body

    def test_done(self, database: pathlib.Path) -> None:
        _set(database, 4, status=models.Status.DONE)
        client = web.create_app(database).test_client()

        body = client.get("/branches/4").get_data(as_text=True)

        header = body.split("<header", 1)[1].split("</header>", 1)[0]
        assert '<span class="square n-done"></span>' in header
        assert 'aria-label="Status: done"' in header


class TestPruneInFooter:
    def test_happy_path(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        body = client.get("/branches/2").get_data(as_text=True)

        footer = body.split('class="panel-footer"', 1)[1]
        assert 'id="save-status"' in footer
        assert 'class="prune"' in footer
        assert "✂ prune" in footer
        assert footer.index('id="save-status"') < footer.index('class="prune"')
```

`TestPruneButton` (trunk has no prune) stays unchanged.

- [ ] **Step 2: Run and verify they fail**

Run: `uv run pytest tests/test_web.py -k "StatusMenu or PruneInFooter" -v`
Expected: FAIL (no `popovertarget`, no `panel-footer`).

- [ ] **Step 3: Implement the markup**

In `branch.html`: put the trigger before the title input in `<header>`. Put the menu right after `</header>`, with the current status's item `aria-checked="true"`. Delete the `.status-buttons` div. Wrap `#save-status` in `.panel-footer` and append the prune button inside `{% if branch.parent %}`.

CSS: delete the `.status-buttons` rules. Add:
- `.status-trigger`: no border or background, padding `1px 3px`, radius 4px, pointer cursor; hover/focus-visible background `var(--line)`. The inner square has `margin-right: 0`.
- `.status-menu`: `margin: 0; padding: 4px; border: 1px solid var(--line); border-radius: 6px; background: var(--panel); position: fixed;`. Items are block buttons in the `.ref` style (font-size .8rem, square + text, hover/focus background `var(--line)`). The `aria-checked="true"` item uses `font-weight: 600`.
- `.panel-footer`: `display: flex; align-items: center; justify-content: space-between; margin-top: 8px;`. `.save-status` loses its top margin.
- `.prune`: keep the old pill look (red border/text `#d1435b`, `font-size: .8rem`, `padding: 2px 10px`, radius 999px, transparent background).

- [ ] **Step 4: Run the tests, update the snapshot**

Run: `uv run pytest tests/test_web.py -k "StatusMenu or PruneInFooter or PruneButton or BranchLabels" -v`, then `uv run pytest tests/test_web.py::TestBranchPanel --snapshot-update`. Check the snapshot diff in `tests/__snapshots__/test_web.ambr`: it should only show the header/menu/footer changes.
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/saikei/templates/branch.html src/saikei/static/page.css tests/
git commit -m "feat: status square dropdown in panel header, prune in footer"
```

### Task 2: Menu behaviour in page.js

**Files:**
- Modify: `src/saikei/static/page.js` (new block next to the panel keyboard handlers; Escape guard in the existing `keydown` handler at ~line 140)
- Test: `tests/test_web.py`

**Interfaces:**
- Consumes: `.status-trigger`, `#status-menu`, `[role="menuitemradio"]`, `aria-checked` from Task 1.

- [ ] **Step 1: Failing script test**

```python
class TestStatusMenuScript:
    def test_happy_path(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        script = client.get("/static/page.js").get_data(as_text=True)

        assert "#status-menu" in script
        assert '"toggle"' in script
        assert ':popover-open' in script
        assert '[aria-checked="true"]' in script
        assert "ArrowDown" in script and "ArrowUp" in script
```

- [ ] **Step 2: Run and verify it fails**

Run: `uv run pytest tests/test_web.py::TestStatusMenuScript -v`
Expected: FAIL.

- [ ] **Step 3: Implement**

- `toggle` listener (capture on `document`, since `toggle` doesn't bubble) for `#status-menu`: when `newState === "open"`, set the menu's `top`/`left` from the trigger's `getBoundingClientRect()` (`top = rect.bottom + 4`, `left = rect.left`) and focus the item with `[aria-checked="true"]`.
- `keydown` on a focused menu item: ArrowDown/ArrowUp move focus to the next/previous item, wrapping around, with `preventDefault`. Enter and Space work natively on buttons.
- Existing Escape handler: before closing the panel, return early if `panel.querySelector("#status-menu:popover-open")` exists. The native popover closes itself and returns focus to the trigger.

- [ ] **Step 4: Run all checks**

Run: `uv run pytest && uv run ruff format && uv run ruff check && uv run pyright`
Expected: all pass.

- [ ] **Step 5: Manual check in the browser**

Run `bonsai ui` and open a branch. Test: click the square → menu opens under it with the current item focused; arrows move; Enter sets the status; outside click closes; Esc closes the menu, then a second Esc closes the panel; a status change that needs confirmation shows the confirm box; prune sits bottom right.

- [ ] **Step 6: Commit**

```bash
git add src/saikei/static/page.js tests/test_web.py
git commit -m "feat: status menu placement, arrow keys, Escape"
```
