# Entrypoints Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ship the `aiprojman` CLI (agent entrypoint) and a Flask web UI (human entrypoint), both calling one shared core layer.

**Architecture:** `core.py` holds every action. `cli.py` (click) and `web.py` (Flask) are thin adapters that call `core` and hold no logic. The CLI starts the web UI via `aiprojman ui`.

**Tech Stack:** Python 3.14, click 8.5, Flask 3.1, pytest, ruff, pyright strict.

**Spec:** `docs/superpowers/specs/2026-11-22-entrypoints-design.md`

## Global Constraints

- Import modules, not classes or functions (`from aiprojman import core`, then `core.version()`).
- Strict typing, no `Any`; every `# type: ignore` needs a comment.
- Tests: `class TestSomeFunction` per public function, `test_happy_path` minimum, arrange/act/assert comments.
- Logging via stdlib `logging`, configured once in the CLI group; no `print` except click's `click.echo` for command output.
- No new dependencies.
- Anti-goal: logic in `cli.py` or `web.py` instead of `core.py`.
- Before every commit: `poetry run ruff format && poetry run ruff check && poetry run pyright && poetry run pytest` all pass.

## Review Focus

- `aiprojman ui --port 0` or `--port 70000` → click usage error (exit code 2), not a crash deep in Werkzeug. Test in Task 3.
- `aiprojman ui --host 0.0.0.0` → UI has no auth, so a warning is logged that it is reachable from the network. Test in Task 3.
- The template must ship inside the package (`src/aiprojman/templates/`), so the page renders from an installed wheel, not only from the repo. Covered by the Task 2 test client rendering via `create_app()`.
- Port already in use → Werkzeug's `OSError` propagates (fail loudly); no test, do not catch it.
- `aiprojman` with no subcommand → click's default help output; no custom handling.

---

### Task 1: Core layer and `aiprojman version`

**Files:**
- Create: `src/aiprojman/core.py`
- Create: `src/aiprojman/cli.py`
- Modify: `pyproject.toml` (add `[project.scripts]`)
- Test: `tests/test_core.py`, `tests/test_cli.py`

**Interfaces:**
- Produces: `core.version() -> str`; `cli.main` (click group, the `aiprojman` command).

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_core.py
class TestVersion:
    def test_happy_path(self) -> None:
        # Arrange / Act
        actual = core.version()
        # Assert
        assert actual == aiprojman.__version__


# tests/test_cli.py
class TestVersion:
    def test_happy_path(self) -> None:
        # Arrange
        runner = click.testing.CliRunner()
        # Act
        result = runner.invoke(cli.main, ["version"])
        # Assert
        assert result.exit_code == 0
        assert result.output == f"{aiprojman.__version__}\n"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `poetry run pytest tests/test_core.py tests/test_cli.py -v`
Expected: FAIL with import errors for `aiprojman.core` / `aiprojman.cli`.

- [ ] **Step 3: Implement**

- `core.version() -> str` returns `aiprojman.__version__`.
- `cli.main`: `@click.group()` whose callback runs `logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")`.
- `cli.version` command: `click.echo(core.version())`.
- `pyproject.toml`: `[project.scripts]` → `aiprojman = "aiprojman.cli:main"`, then `poetry install` so the command exists.

- [ ] **Step 4: Run tests and the installed command**

Run: `poetry run pytest -v && poetry run aiprojman version`
Expected: all PASS; command prints `0.1.0`.

- [ ] **Step 5: Commit**

```bash
git add src/aiprojman/core.py src/aiprojman/cli.py pyproject.toml tests/test_core.py tests/test_cli.py
git commit -m "feat: add core layer and aiprojman version command"
```

### Task 2: Web app with placeholder page

**Files:**
- Create: `src/aiprojman/web.py`
- Create: `src/aiprojman/templates/index.html`
- Test: `tests/test_web.py`

**Interfaces:**
- Consumes: `core.version() -> str`.
- Produces: `web.create_app() -> flask.Flask`; `web.run(host: str, port: int) -> None` (starts the dev server with `create_app().run(host=host, port=port)`; blocks).

- [ ] **Step 1: Write the failing test**

```python
class TestCreateApp:
    def test_happy_path(self) -> None:
        # Arrange
        client = web.create_app().test_client()
        # Act
        response = client.get("/")
        # Assert
        assert response.status_code == 200
        body = response.get_data(as_text=True)
        assert "aiprojman" in body
        assert aiprojman.__version__ in body
```

- [ ] **Step 2: Run test to verify it fails**

Run: `poetry run pytest tests/test_web.py -v`
Expected: FAIL with import error for `aiprojman.web`.

- [ ] **Step 3: Implement `create_app` and `run` in `src/aiprojman/web.py`**

`create_app` builds `flask.Flask(__name__)` (templates resolve from the package's `templates/` folder) with route `/` rendering `index.html` with `version=core.version()`. Template: minimal HTML page, `<title>aiprojman</title>`, heading "aiprojman", the version, one line saying goals will appear here. `run` is untested (blocks); Task 3 fakes it.

- [ ] **Step 4: Run tests**

Run: `poetry run pytest -v`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add src/aiprojman/web.py src/aiprojman/templates/index.html tests/test_web.py
git commit -m "feat: add web ui placeholder page"
```

### Task 3: `aiprojman ui` command

**Files:**
- Modify: `src/aiprojman/cli.py`
- Test: `tests/test_cli.py`

**Interfaces:**
- Consumes: `web.run(host: str, port: int) -> None`.
- Produces: `aiprojman ui [--host TEXT] [--port INTEGER RANGE]`, defaults `127.0.0.1` and `5000`.

- [ ] **Step 1: Write the failing tests** (in `class TestUi`, faking `web.run` via `monkeypatch.setattr(web, "run", fake)` where `fake` records its arguments)

- `test_happy_path`: `invoke(cli.main, ["ui"])` → exit 0, fake called with `("127.0.0.1", 5000)`, `caplog` contains `http://127.0.0.1:5000`.
- `test_custom_host_and_port`: `["ui", "--host", "localhost", "--port", "8123"]` → fake called with `("localhost", 8123)`.
- `test_rejects_invalid_port`, parametrized with `pytest.param("0", id="zero")`, `pytest.param("70000", id="above_max")`: exit code 2, fake not called.
- `test_warns_when_reachable_from_network`: `["ui", "--host", "0.0.0.0"]` → `caplog` has a WARNING record containing `no authentication`.
- Hosts that count as local (no warning): `127.0.0.1`, `localhost`, `::1`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `poetry run pytest tests/test_cli.py::TestUi -v`
Expected: FAIL with "No such command 'ui'".

- [ ] **Step 3: Implement the `ui` command in `src/aiprojman/cli.py`**

Options: `--host` default `"127.0.0.1"`; `--port` `type=click.IntRange(1, 65535)`, default `5000`. Log `INFO` `"starting web ui url=http://{host}:{port}"`, log the warning for non-local hosts, then call `web.run(host, port)`. The local-host check is a decision about the UI's exposure, so it lives in `core` as `core.is_local_host(host: str) -> bool`, with its own `TestIsLocalHost` (parametrized over the three local hosts → True, `0.0.0.0` and `192.168.1.10` → False).

- [ ] **Step 4: Run all checks and try it**

Run: `poetry run ruff format && poetry run ruff check && poetry run pyright && poetry run pytest -v`
Expected: all clean, all PASS.
Manual: `poetry run aiprojman ui`, open `http://127.0.0.1:5000`, page shows "aiprojman" and `0.1.0`; Ctrl+C stops it.

- [ ] **Step 5: Commit**

```bash
git add src/aiprojman/core.py src/aiprojman/cli.py tests/test_core.py tests/test_cli.py
git commit -m "feat: add aiprojman ui command"
```
