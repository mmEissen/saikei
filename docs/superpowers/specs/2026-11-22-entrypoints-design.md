# Entrypoints design

Goal (from `goals.md`): create the raw entrypoints for the agent (CLI) and the human (web UI).

## Intent

The CLI and the web UI must always be able to do everything. The human gardens in the UI, the agent acts through the CLI, and the UI updates live so the human can follow along. This step only creates the two entrypoints and the shared layer between them; no goal data yet.

## Approaches

- **A. CLI and UI both call a shared core layer that works on the data directly (picked).** The CLI works without the UI running, and every action has one code path. Live sync (later) via the web server noticing database changes and pushing them to the browser.
- B. CLI as an HTTP client of the running web server. Instant live updates, but the agent depends on the server running and every action needs an endpoint plus a CLI wrapper.
- Dropped: a separate background service. Too heavy for an MVP.

## Design

- `src/aiprojman/core.py`: shared actions. For now one: `version() -> str`. It proves the pattern: both entrypoints call core, neither holds logic of its own.
- `src/aiprojman/cli.py`: click group `main`, installed as the `aiprojman` command via `[project.scripts]`.
  - `aiprojman version`: prints `core.version()`.
  - `aiprojman ui [--host 127.0.0.1] [--port 8765]`: starts the web UI and logs the URL.
- `src/aiprojman/web.py`: `create_app() -> flask.Flask`. Route `/` renders a placeholder page (title, version from `core.version()`) from a template in `src/aiprojman/templates/`.
- Logging: stdlib `logging`, configured once in the CLI group.
- Tests: click `CliRunner` for `version` and `ui` (server start replaced by a fake), Flask test client for `/`, unit test for `core.version()`.

## Goals, non-goals, anti-goals

- Goal: `aiprojman version` and `aiprojman ui` work after `poetry install`; the page loads in a browser.
- Non-goals: goal data, database, live sync, auth, opening a browser automatically, any JS framework.
- Anti-goal: logic living in `cli.py` or `web.py` instead of `core.py`.

## Left to the builder

- Wording and minimal styling of the placeholder page.
- Whether `ui` uses `app.run` or Werkzeug's `run_simple` (Flask's dev server is fine for a local single-user tool).
