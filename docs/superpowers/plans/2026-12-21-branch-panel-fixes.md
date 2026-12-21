# Branch panel fixes Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Tree and details panel show ownership, session and design/plan clearly, as in the approved mockup.

**Architecture:** Template + CSS changes in `_label.html`, `branch.html`, `page.css`; `markdown.file_link` gains a label; the request-changes route and `core.request_changes` go.

**Tech Stack:** Flask, Jinja, htmx, plain CSS; pytest + Playwright.

**Spec:** `docs/superpowers/specs/2026-12-21-branch-panel-fixes-design.md` (mockup: https://claude.ai/artifact/LEvyHVarxcofXSYoDrPjnH)

## Global Constraints

- Colours only from `page.css` tokens; one new token `--owned` (light `#f6b5cd`, dark `#6b3a55`).
- Approval colour is `--done`; white icon on filled green, `--done` icon and border on white.
- No code comments added (user rule).
- Run `uv run ruff format && uv run ruff check`, `uv run pyright`, `uv run pytest` before done.

## Review Focus

- Locked panel (proposal waiting): switch and approve buttons disabled, as today's controls are. Test in Task 2 and 3.
- Proposed (preview) panel: no Agent row. Test in Task 2.
- Done branch without session: no session button (today's condition `branch.session_id or (not locked and status != done)`). Test in Task 2.
- Old `changes_requested` document: pill renders, no approve buttons. Test in Task 3.
- Dark mode: `--owned` defined in the dark block. Checked by screenshot in Task 4.

---

### Task 1: Tree square carries the agent mark

**Files:**
- Modify: `src/saikei/templates/_label.html`, `src/saikei/static/page.css`
- Test: `tests/test_web.py` (`TestSetOwned.test_badge_in_tree`), `tests/test_browser.py` (`test_owned_toggle_shows_badge`)

- [ ] **Step 1: Update tests.** `test_badge_in_tree`: `assert body.count('class="square-agent"') == 1` and `'owned-badge' not in body`. Browser test: expect `a.branch[data-branch-id="2"] .square .square-agent` count 1, `a.branch .square-agent` count 1.
- [ ] **Step 2: Run, expect FAIL.** `uv run pytest tests/test_web.py -k badge_in_tree -n0`
- [ ] **Step 3: Implement.** In `label(ref)`, when `ref.owned`, put `<svg class="agent square-agent" role="img" aria-label="Owned">` (with `<title>Owned</title>`) inside the `.square` span; remove the `.owned-badge` span. CSS: `.square` becomes `display:inline-flex; align-items:center; justify-content:center`; `.square-agent` white stroke, white eye fill, sized to fit the square (`width/height: 90%`). Drop `.owned-badge` rule.
- [ ] **Step 4: Run, expect PASS.** Same command plus `-k owned` in `tests/test_browser.py`.
- [ ] **Step 5: Commit** `feat(ui): agent mark inside the status square (#161)`

### Task 2: Agent row with owned switch and session button

**Files:**
- Modify: `src/saikei/templates/branch.html`, `src/saikei/static/page.css`
- Test: `tests/test_web.py` (`TestSetOwned`, new `TestAgentRow`), `tests/test_browser.py` (owned toggle, session tests)

**Interfaces:** Produces `.owned-switch` (`role="switch"`, `aria-checked`), `.session-button` with `.idle` text "Start session" / "Resume session" and `.busy` text "Starting session…" / "Opening session…".

- [ ] **Step 1: Tests.**
  - `TestSetOwned.test_marks_and_clears`: header contains no `owned`; body contains `class="owned-switch" role="switch" aria-checked="true"` then `"false"` after clearing; switch text "Owned" / "Not owned"; `title="Changes apply without asking"` / `title="Changes ask first"`.
  - `TestAgentRow.test_start_without_session`: branch 2 panel has "Start session", not "Resume session".
  - `test_resume_with_session`: after `core.link_session(engine, 2, "s1")` panel has "Resume session".
  - `test_no_row_in_proposed_panel`: preview panel (existing `_propose_rename` helper, proposed view) has no `owned-switch` and no `session-button`.
  - `test_locked_switch_disabled`: with a waiting proposal, `owned-switch` has `disabled`.
  - `test_done_without_session_has_no_button`: done branch without session has no `session-button`.
  - `test_owned_panel_strip`: owned branch panel root has class `owned`.
  - Browser: owned toggle clicks `get_by_role("switch", name="Not owned")`, expects `aria-checked="true"`; session test clicks `get_by_role("button", name="Start session")`.
- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement.** Remove `.owned-trigger` from header and the `<p class="session">`. Add `<dt>Agent</dt><dd class="agent-row">` after Children (only when `not proposed`): owned switch (same `hx-post` and `hx-vals` as the old trigger; agent icon in a `.knob` circle; label), then the session button under today's condition. Add class `owned` to `.branch-panel` when `branch.owned`; CSS draws a 3px `--doing` top border. Add `--owned` token (both modes). Switch on: `--owned` fill, `--fg` text; off: `--panel` fill, dashed `--edge` border, `--muted` text. Session button: speech-bubble svg icon (path `M2.5 3.5h11v7.5h-6.5l-3 2.5v-2.5h-1.5z`). Remove `.owned-trigger` CSS.
- [ ] **Step 4: Run, expect PASS.** `uv run pytest tests/test_web.py tests/test_browser.py -k "owned or session or Agent"`
- [ ] **Step 5: Commit** `feat(ui): agent row with owned switch and session button (#161)`

### Task 3: Design and plan pills with approval buttons; request changes removed

**Files:**
- Modify: `src/saikei/markdown.py`, `src/saikei/templates/branch.html`, `src/saikei/static/page.css`, `src/saikei/web.py`, `src/saikei/core.py`
- Test: `tests/test_markdown.py`, `tests/test_web.py`, `tests/test_core.py` (remove `request_changes` tests), `tests/test_browser.py`

**Interfaces:** `markdown.file_link(path: str, label: str | None = None) -> markupsafe.Markup` — link text is `label` when given, else `path`; target and `hx-vals` keep `path`.

- [ ] **Step 1: Tests.**
  - `test_file_link_label`: `file_link("docs/a.md", "Plan")` ends with `>Plan</a>` and keeps `hx-vals` path `docs/a.md`.
  - `test_panel_rows`: page has `>Design</a>`, `title="docs/d.md"`, `aria-label="Approve design"`; no "Request changes"; no `<h3>Design`.
  - `test_plan_row_build_buttons`: `aria-label="Approve, build inline"` and `aria-label="Approve, build with subagents"`.
  - `test_plan_approved_shows_mode`: after approving with subagents, the subagents button is `aria-pressed="true"` and `disabled`; inline is `disabled`, `aria-pressed="false"`.
  - `test_changes_requested_old_row`: set state via direct DB update to `CHANGES_REQUESTED`; pill renders with `title` containing "Changes requested"; no approve buttons.
  - `test_locked_panel_has_no_buttons`: assert no `aria-label="Approve` in locked pages.
  - `test_request_changes_route_gone`: `POST /branches/2/documents/design/changes` returns 404 or 405.
  - Delete the three `/changes` web tests, `core.request_changes` tests, and browser `test_request_changes_adds_thread`.
  - Browser: `test_design_row_approve` clicks `get_by_role("button", name="Approve design")`, expects the approved mark `get_by_role("img", name="Design approved")`; `test_plan_row_build_with_subagents` clicks `name="Approve, build with subagents"`, expects that button `aria-pressed="true"`.
- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement.** One `<div class="documents">` holds a `.doc-pill` per attached document: `file_link(path, label)` with file icon and `title=path`, then `.approve` round buttons: design waiting → one check; plan waiting → robot (inline) and two-robot (subagents) using today's `hx-post`/`hx-vals`; approved → same buttons `disabled`, chosen one `aria-pressed="true"` styled filled `--done` with white icon, other greyed; design approved → filled check `role="img" aria-label="Design approved"`. Buttons `disabled` when `locked or proposed`. Remove `request_changes` route in `web.py`, `core.request_changes` and its now-unused error class if nothing else raises it. CSS: remove `.document-row`, `.document-actions`, `.request-changes` rules; add `.documents`, `.doc-pill`, `.approve` per spec colours.
- [ ] **Step 4: Run, expect PASS.** `uv run pytest -k "document or file_link or plan or design"`
- [ ] **Step 5: Commit** `feat(ui): design and plan pills with approval buttons; drop request changes (#161)`

### Task 4: Full checks

- [ ] `uv run ruff format && uv run ruff check && uv run pyright && uv run pytest` — all green.
- [ ] Screenshot test in `tests/scratch/` (light and `color_scheme="dark"`) of an owned branch with design approved + plan waiting; read PNGs, compare with mockup.
- [ ] Commit fixes if any.
