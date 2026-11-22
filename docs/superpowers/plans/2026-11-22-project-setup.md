# Project Setup Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `aiprojman init` starts a project (database + root goal); `aiprojman ui` opens the project or tells the user to run init.

**Architecture:** `core.init_project` and `core.open_project` own the logic on top of `db.find_database` / `db.open_database`; `cli.py` wraps them. No UI counterpart for init.

**Tech Stack:** Python 3.14, click, SQLAlchemy 2, pytest, pyright strict.

**Spec:** `docs/superpowers/specs/2026-11-22-project-setup-design.md`

## Global Constraints

- Project folder layout: `.aiprojman/aiprojman.db` and `.aiprojman/.gitignore` with content `*\n`.
- Root goal: `parent_id=None`, `rank=0`, `status=models.Status.TODO`.
- CLI errors: `click.ClickException` (exit code 1), message text as in the spec.
- Import modules, not names; strict typing; test classes per public function; arrange/act/assert.
- Before every commit: `poetry run ruff format && poetry run ruff check && poetry run pyright && poetry run pytest` all pass.

## Review Focus

- `aiprojman init` in a folder that already has a project → error, existing database byte-identical afterwards. Test in Task 1.
- `aiprojman init` in a subfolder of a project → allowed, creates a nested project. Test in Task 1.
- Empty title (`aiprojman init ""`) → click usage error, nothing created. Test in Task 2.
- Existing `TestUi` tests start `ui` without a project → must now run inside an initialised `tmp_path` (`monkeypatch.chdir`). Handled in Task 2.
- `.aiprojman/` exists without a database (left over, empty) → init proceeds and creates it. Test in Task 1.

---

### Task 1: `init_project` and `open_project` in core

**Files:**
- Modify: `src/aiprojman/core.py`
- Test: `tests/test_core.py`

**Interfaces:**
- Consumes: `db.DATABASE_PATH`, `db.find_database(start) -> Path`, `db.open_database(path) -> Engine`, `db.ProjectNotFoundError`, `models.Goal`, `models.Status`.
- Produces:
  - `class core.ProjectExistsError(Exception)`, message `f"an aiprojman project already exists in {folder}"`
  - `core.init_project(folder: pathlib.Path, title: str, description: str = "") -> pathlib.Path` (database path)
  - `core.open_project(folder: pathlib.Path) -> sqlalchemy.Engine` (raises `db.ProjectNotFoundError`)

- [ ] **Step 1: Write the failing tests**

`class TestInitProject`:
- `test_happy_path`: `init_project(tmp_path, "AiProjMan", "Build a tool")` → returns `tmp_path / ".aiprojman" / "aiprojman.db"` which exists; `(tmp_path / ".aiprojman" / ".gitignore").read_text() == "*\n"`; the database holds exactly one goal: title `"AiProjMan"`, description `"Build a tool"`, `parent_id is None`, `rank == 0`, `status is models.Status.TODO`.
- `test_refuses_existing_project`: init once, record `database.read_bytes()`, init again → `pytest.raises(core.ProjectExistsError)`; bytes unchanged.
- `test_allows_project_inside_another`: init `tmp_path`, init `tmp_path / "sub"` (created) → both databases exist.
- `test_completes_leftover_folder`: `(tmp_path / ".aiprojman").mkdir()` then init → database and `.gitignore` exist.

`class TestOpenProject`:
- `test_happy_path`: init `tmp_path`, `open_project(tmp_path / "a" / "b")` (created) → engine whose database holds the root goal.
- `test_raises_outside_project`: empty `tmp_path` → `pytest.raises(db.ProjectNotFoundError)`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `poetry run pytest tests/test_core.py -v`
Expected: FAIL, `init_project` / `open_project` missing.

- [ ] **Step 3: Implement in `src/aiprojman/core.py`**

`init_project`: check `(folder / db.DATABASE_PATH).exists()` first; `mkdir(exist_ok=True)` the `.aiprojman` folder; write `.gitignore`; `db.open_database`; add the root goal in a session; commit; dispose the engine.

- [ ] **Step 4: Run tests**

Run: `poetry run pytest -v`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add src/aiprojman/core.py tests/test_core.py
git commit -m "feat: add init_project and open_project to core"
```

### Task 2: `aiprojman init` and project check in `aiprojman ui`

**Files:**
- Modify: `src/aiprojman/cli.py`
- Test: `tests/test_cli.py`

**Interfaces:**
- Consumes: `core.init_project`, `core.open_project`, `core.ProjectExistsError`, `db.ProjectNotFoundError`.
- Produces: `aiprojman init TITLE [--goal TEXT]`; `ui` fails outside a project.

- [ ] **Step 1: Write the failing tests** (all run with `monkeypatch.chdir(tmp_path)`)

`class TestInit`:
- `test_happy_path`: `invoke(cli.main, ["init", "AiProjMan", "--goal", "Build a tool"])` → exit 0; output contains `.aiprojman/aiprojman.db`; database exists.
- `test_refuses_existing_project`: init twice → second exit code 1, output contains `already exists`.
- `test_rejects_empty_title`: `["init", ""]` → exit code 2, no `.aiprojman` folder.

`class TestUi` changes:
- The `fake_run` fixture's tests now also `monkeypatch.chdir(tmp_path)` and `core.init_project(tmp_path, "Test")` in a shared fixture `project`.
- `test_fails_outside_project`: no init → exit code 1, output contains `run \`aiprojman init\` first`, `fake_run.calls == []`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `poetry run pytest tests/test_cli.py -v`
Expected: FAIL, `No such command 'init'`; `test_fails_outside_project` fails (ui starts without a project).

- [ ] **Step 3: Implement in `src/aiprojman/cli.py`**

`init`: `click.argument("title")` with a callback or check rejecting empty/blank titles as `click.BadParameter`; `--goal` default `""`; call `core.init_project(pathlib.Path.cwd(), ...)`, echo the path; map `core.ProjectExistsError` to `click.ClickException(str(error))`. `ui`: call `core.open_project(pathlib.Path.cwd())` before `web.run`, dispose the engine; map `db.ProjectNotFoundError` to `click.ClickException(f"{error} — run \`aiprojman init\` first")`.

- [ ] **Step 4: Run all checks and try it**

Run: `poetry run ruff format && poetry run ruff check && poetry run pyright && poetry run pytest -v`
Expected: all clean, all PASS.
Manual in a scratch folder: `aiprojman ui` → error telling to run init; `aiprojman init "Test"` → prints path; second init → error.

- [ ] **Step 5: Commit**

```bash
git add src/aiprojman/cli.py tests/test_cli.py
git commit -m "feat: add aiprojman init and require a project for aiprojman ui"
```
