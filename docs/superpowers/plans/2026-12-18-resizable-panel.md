# Resizable Side Panel Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** The side panel can be resized by drag or keyboard; the width persists; no narrow-window overlay.
**Architecture:** A separator element before `#panel` sets a CSS variable `--panel-width` on `#panel` from pointer/keyboard events; `localStorage["panelWidth"]` keeps it.
**Tech Stack:** vanilla JS, CSS, Jinja, pytest-playwright.
**Spec:** docs/superpowers/specs/2026-12-18-resizable-panel-design.md

## Global Constraints
- Default 360px, min 280px, max `innerWidth - 48`, step 16px. No agent-written code comments. No `wait_for_timeout` in tests.

## Review Focus
- Panel empty (closed): handle hidden, takes no space.
- Stored width larger than the current window: clamped on load.
- Dragging the handle must not start a branch drag or text selection.

---

### Task 1: Resizable panel

**Files:** Modify `src/saikei/templates/index.html`, `src/saikei/static/page.css`, `src/saikei/static/page.js`; Test `tests/test_browser.py`.

- [ ] Step 1: Failing browser tests:
  - `test_panel_resize_by_drag`: open panel, drag `.panel-resizer` 100px left; `#panel` width grows by ~100 (±2).
  - `test_panel_width_persists`: after a drag, reload, open panel; same width (±1).
  - `test_panel_resize_keyboard_and_reset`: focus handle, ArrowLeft twice → +32; double-click → 360.
  - `test_panel_width_clamped`: drag far right → 280; drag far left → viewport width − 48 (±2).
  - `test_panel_beside_tree_on_narrow_window`: viewport 700px; panel's left ≥ canvas right (no overlay).
  - Delete `test_compost_drag_inside_overlay_panel_cancels` (overlay gone).
- [ ] Step 2: Run `uv run pytest tests/test_browser.py -k panel_` → FAIL.
- [ ] Step 3: Implement: separator `<div class="panel-resizer" role="separator" aria-orientation="vertical" aria-label="Panel width" tabindex="0">` before `#panel`; CSS `#panel { width: var(--panel-width, 360px) }`, handle hidden via `:has(+ #panel:empty)`; remove the 800px media query; JS pointer capture + keyboard + dblclick + localStorage, clamp on load and on window resize.
- [ ] Step 4: Run tests → PASS; full `uv run pytest`, `ruff`, `pyright` green.
- [ ] Step 5: Commit `feat(web): resizable side panel`.
