# Headless browser testing (#47)

## Why
Agents can't see the UI. Flask test-client tests never run `page.js`, so the recent Safari/Firefox focus and click bugs (969cc4e) were invisible to them. Agents need to (a) keep JS behaviour covered by regression tests and (b) poke the running UI while developing and look at screenshots.

## Goals
- `uv run pytest` runs browser tests in Chromium, WebKit (Safari engine) and Firefox, headless, locally and in CI.
- A `live_url` fixture serves `web.create_app` for a fresh temp project on a random port, threaded (the SSE endpoint holds a connection open), stopped after the test.
- First tests: page loads and tree renders with no console errors; the status menu click regression from 969cc4e (open menu, choose a status, status changes) in all three browsers.
- Live poking reuses the same fixtures: an agent writes a throwaway test in `tests/scratch/` (gitignored), runs it by path with `--browser webkit` etc., calls `page.screenshot(path=...)`, then reads the PNG. Scratch tests don't run in a plain `uv run pytest`.
- AGENTS.md documents: browser install command, how to run browser tests, how to poke the UI.

## Non-goals
- No screenshot/pixel comparison tests (flaky; SVG snapshots cover visuals).
- No porting of existing test-client tests to the browser.
- No Playwright MCP / node tooling.

## Approaches
1. **Python Playwright for both** (chosen): `pytest-playwright` dev dep; one toolchain, agent-neutral (any agent can run pytest), same fixture for tests and poking. Poking is write-snippet-run, less fluid than click tools.
2. Python Playwright tests + Playwright MCP for poking: fluid interactive tools, but adds node, Claude/MCP-only, second browser install.
3. Selenium: needs drivers, no WebKit. Dropped.

## Decided
- Browsers chosen via pytest-playwright's `--browser` option in `addopts`, so every browser test runs in all three.
- CI: add `uv run playwright install --with-deps chromium webkit firefox` before pytest.
- `_project` helper moves from `test_web.py` to `conftest.py` so browser tests seed data the same way.

## Left to the builder
- How scratch tests stay out of the default run but run when named (e.g. `norecursedirs`, `collect_ignore`); verify both directions.
- Thread/server mechanics (`werkzeug.serving.make_server` likely).
- Exact selectors and assertions in the two first tests.
