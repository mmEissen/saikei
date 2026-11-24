# Headless Browser Testing Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Browser tests for `page.js` in Chromium, WebKit and Firefox, plus a documented way for agents to poke the live UI and read screenshots.

**Architecture:** `pytest-playwright` drives headless browsers against `web.create_app` served from a background thread by `werkzeug.serving.make_server` on 127.0.0.1, port 0. Live poking reuses the same fixtures via throwaway tests in gitignored `tests/scratch/`.

**Tech Stack:** Python 3.14, pytest, pytest-playwright, Flask/werkzeug, htmx.

**Spec:** `docs/superpowers/specs/2026-11-24-headless-browser-testing-design.md`

## Global Constraints

- Browsers: `chromium`, `webkit`, `firefox`, all headless, every browser test runs in all three.
- No screenshot/pixel comparison tests. No node tooling.
- Must pass `uv run ruff format && uv run ruff check`, `uv run pyright` (strict, includes tests), `uv run pytest`.
- Follow `rules/general.md` and `rules/python.md`.

## Review Focus

1. Server with an open SSE stream (`/events`) must still shut down at fixture teardown; the test run must not hang. Covered: every browser test loads `/`, which opens SSE.
2. `_guard_request` rejects non-localhost/IP hosts: serve and navigate on `127.0.0.1`, never a hostname.
3. Port clashes between parallel runs: bind port 0, read the real port from the server.
4. Browsers not installed locally: pytest-playwright's own error names `playwright install`; AGENTS.md lists the command. No extra code.
5. Scratch tests leaking into the default run, or being un-runnable by path. Verified in Task 3 both directions.

---

### Task 1: Live server fixture + smoke test in three browsers

**Files:**
- Modify: `pyproject.toml` (dev dep `pytest-playwright` with the repo's `(>=x,<next-major)` style; `[tool.pytest.ini_options] addopts = "--browser chromium --browser webkit --browser firefox"`)
- Modify: `tests/conftest.py` (shared project helper, `live_url` fixture)
- Modify: `tests/test_web.py` (use the shared helper instead of its own `_project`)
- Create: `tests/test_browser.py`
- Modify: `.github/workflows/ci.yml` (`- run: uv run playwright install --with-deps chromium webkit firefox` after `uv sync --locked`)
- Modify: `AGENTS.md` Commands: `Install browsers (once): uv run playwright install chromium webkit firefox`
- Modify: `uv.lock` (via `uv add --dev`)

**Interfaces:**
- Produces:
  - `make_project(folder: pathlib.Path, *branches: tuple[int, str]) -> pathlib.Path` — today's `_project` from `test_web.py`, moved so both test files share one definition (importable from `conftest`, or exposed as a fixture; builder picks what pyright strict accepts cleanly).
  - fixture `live_url(tmp_path) -> Iterator[str]`: project with root "Root" (1) and branches A (2, child of 1), B (3, child of 1), C (4, child of 2); serves it threaded on `127.0.0.1:0`; yields `"http://127.0.0.1:PORT"`; shuts the server down and joins the thread on teardown.

- [ ] **Step 1: Add the dependency and browsers**

Run: `uv add --dev pytest-playwright && uv run playwright install chromium webkit firefox`
Expected: lock updated, three browsers downloaded.

- [ ] **Step 2: Write the failing smoke test** in `tests/test_browser.py`

```python
def test_page_shows_tree_without_errors(
    page: playwright.sync_api.Page, live_url: str
) -> None:
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on(
        "console",
        lambda message: (
            errors.append(message.text) if message.type == "error" else None
        ),
    )

    page.goto(live_url)

    playwright.sync_api.expect(page.locator('[data-branch-id="4"]')).to_be_visible()
    assert errors == []
```

- [ ] **Step 3: Run it to verify it fails**

Run: `uv run pytest tests/test_browser.py -v`
Expected: 3 errors, fixture `live_url` not found.

- [ ] **Step 4: Move `_project` to the shared `make_project`, add `live_url`**

- [ ] **Step 5: Run to verify it passes, and the suite still passes**

Run: `uv run pytest tests/test_browser.py -v` → 3 passed (`[chromium]`, `[webkit]`, `[firefox]`), run ends without hanging.
Run: `uv run pytest -q && uv run pyright && uv run ruff format --check && uv run ruff check` → all green.

- [ ] **Step 6: Commit** `test: headless browser tests with a live server fixture`

### Task 2: Status menu regression test

**Files:**
- Modify: `tests/test_browser.py`

**Interfaces:**
- Consumes: `live_url`, `page` (pytest-playwright).

The bug from 969cc4e: in WebKit/Firefox, mousedown on the status square or a menu item blurred the panel, a catch-up reload replaced it, and the click was lost. The test does real mouse clicks, which the existing string-match tests in `TestStatusMenuScript` cannot.

- [ ] **Step 1: Write the test**

```python
def test_status_menu_click_changes_status(
    page: playwright.sync_api.Page, live_url: str
) -> None:
    page.goto(live_url)
    page.locator('[data-branch-id="4"]').click()  # opens C's panel

    page.locator(".branch-panel .status-trigger").click()
    playwright.sync_api.expect(page.locator("#status-menu")).to_be_visible()
    page.get_by_role("menuitemradio", name=TARGET).click()

    playwright.sync_api.expect(page.locator('[data-branch-id="4"]')).to_have_attribute(
        "data-status", TARGET
    )
```

`TARGET` = a status C can move to without the confirm flow. Check `core` status rules (and `TestStatus*` in `test_web.py`) and pick it; seed C's status with `_set`-style setup only if no plain transition exists.

- [ ] **Step 2: Prove it catches the bug**

Temporarily drop `.branch-panel .status-trigger, #status-menu button` from the `mousedown` selector in `src/saikei/static/page.js`.
Run: `uv run pytest tests/test_browser.py -k status_menu -v`
Expected: FAIL in at least webkit or firefox. Restore the file. If it passes everywhere, report it; the test does not reproduce the bug and needs rework before commit.

- [ ] **Step 3: Run to verify it passes**

Run: `uv run pytest tests/test_browser.py -v` → 6 passed.

- [ ] **Step 4: Commit** `test: status menu click survives in all browsers`

### Task 3: Scratch tests for poking the UI

**Files:**
- Modify: `.gitignore` (`tests/scratch/`)
- Modify: `pyproject.toml` or `tests/conftest.py` (keep `tests/scratch/` out of a plain `uv run pytest`)
- Modify: `AGENTS.md` (new section "Looking at the UI")

**AGENTS.md section content** (wording builder's, facts these):
- Write a throwaway test in `tests/scratch/` using the `page` and `live_url` fixtures; seed data with `make_project` if the default tree doesn't fit.
- Save views with `page.screenshot(path="tests/scratch/NAME.png")` and read the PNG.
- Run one browser: `uv run pytest tests/scratch/x.py --browser webkit` (WebKit ≈ Safari).
- Scratch tests are gitignored and skipped by a plain `uv run pytest`; turn what you learned into a real test in `tests/test_browser.py` when it guards behaviour.

- [ ] **Step 1: Exclude scratch from default collection**

- [ ] **Step 2: Verify both directions**

Create `tests/scratch/test_try.py` with a test that goes to `live_url` and writes `tests/scratch/try.png`.
Run: `uv run pytest -q` → same count as after Task 2, `test_try` not collected.
Run: `uv run pytest tests/scratch/test_try.py --browser webkit` → 1 passed, `tests/scratch/try.png` exists. Note `--browser` on the command line must override the `addopts` list (only webkit runs); if it appends instead, document the working command.
Run: `git status --short` → nothing under `tests/scratch/`. Delete the scratch files.

- [ ] **Step 3: Write the AGENTS.md section**

- [ ] **Step 4: Commit** `docs: how agents look at the UI with scratch browser tests`
