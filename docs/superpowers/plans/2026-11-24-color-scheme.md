# Color Scheme Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Recolor the UI in the Kasumi Blush palette (pale pink page, white panels, pastel statuses), light and dark.

**Architecture:** All colors live as CSS variables in the two `:root` blocks of `src/saikei/static/page.css`. Swap their values, add `--danger` for the two hardcoded reds.

**Tech Stack:** CSS, pytest (Flask test client), Playwright scratch screenshot.

**Spec:** `docs/superpowers/specs/2026-11-24-color-scheme-design.md`

## Global Constraints
- Values exactly as in the spec's table.
- Small text (`--fg`, `--muted`, `--danger`) at least 4.5:1 on `--panel` and on `--bg`, in light and dark.

## Review Focus
- A hex/rgb color outside `:root`: breaks "one place for color". Pinned by `test_colors_only_in_root`.
- Dark mode `--muted`/`--danger` on `--bg`: easy to miss. Pinned by `test_text_contrast` (both schemes, both backgrounds).
- Focus border (`--todo`) is weak on white: check in the screenshot, report.
- Done ids (`--faint`) are meant to be faint: not tested for contrast.

---

### Task 1: Kasumi Blush palette

**Files:**
- Modify: `src/saikei/static/page.css:1-14` (variables), `:68` (prune border/color), `:131` (save error)
- Modify: `.gitignore` (add `.superpowers/`)
- Test: `tests/test_web.py` (new `class TestColorScheme`)

- [ ] **Step 1: Write the failing tests** in `tests/test_web.py`, following the existing `client.get("/static/page.css")` pattern:
  - `test_colors_only_in_root`: strip the `:root { ... }` blocks (the light one and the one inside `@media (prefers-color-scheme: dark)`); the rest must contain no `#rrggbb`/`#rgb` hex color. `rgb(0 0 0 / .25)` (panel shadow) is allowed.
  - `test_text_contrast`: parse each `:root` block's `--name: #hex` pairs; for light and dark, WCAG contrast of `--fg`, `--muted`, `--danger` against `--panel` and `--bg` is `>= 4.5`. Use a small relative-luminance helper in the test file.
- [ ] **Step 2: Run** `uv run pytest tests/test_web.py -k TestColorScheme`. Expected: FAIL (`#d1435b` outside root; `--danger` missing).
- [ ] **Step 3: Implement:** set the spec's light and dark values; add `--danger`; replace both `#d1435b` uses with `var(--danger)`. Add `.superpowers/` to `.gitignore`.
- [ ] **Step 4: Run** `uv run pytest && uv run ruff format && uv run ruff check && uv run pyright`. Expected: all pass.
- [ ] **Step 5: Screenshot** with a scratch test in `tests/scratch/` (WebKit, `live_url`, branch panel open by clicking a branch), once with `page.emulate_media(color_scheme="light")` and once `"dark"`. Read both PNGs, check pink page, white panels, statuses distinct, focus border visible.
- [ ] **Step 6: Commit**
```bash
git add src/saikei/static/page.css tests/test_web.py .gitignore docs/superpowers/specs/2026-11-24-color-scheme-design.md docs/superpowers/plans/2026-11-24-color-scheme.md
git commit -m "feat: Kasumi Blush sakura color scheme"
```
