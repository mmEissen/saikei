# Data Framework Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Store goals in an in-project SQLite database via typed SQLAlchemy models, upgraded automatically by in-package Alembic migrations.

**Architecture:** `db.py` finds `.aiprojman/aiprojman.db` by walking up from a folder, opens it, and upgrades it to the latest migration. `models.py` holds the typed `Goal` model. `migrations/` is an Alembic environment inside the package, configured in code (no `alembic.ini`).

**Tech Stack:** Python 3.14, SQLAlchemy 2.x, Alembic, SQLite, pytest, pyright strict.

**Spec:** `docs/superpowers/specs/2026-11-22-data-framework-design.md`

## Global Constraints

- Database path inside a project: `.aiprojman/aiprojman.db`.
- Dependencies: add `sqlalchemy` and `alembic`; remove `peewee` and `peewee-migrate`. No others.
- Import modules, not classes or functions; strict typing, no `Any`; every `# type: ignore` needs a comment.
- Tests: `class TestSomeFunction` per public function, `test_happy_path` minimum, arrange/act/assert comments, `pytest.param(..., id=...)` for parametrized cases.
- No CLI command or UI page uses the data in this plan.
- Before every commit: `poetry run ruff format && poetry run ruff check && poetry run pyright && poetry run pytest` all pass.

## Review Focus

- `find_database` started from a file path instead of a folder → searches from the file's folder, does not crash. Test in Task 1.
- `.aiprojman/` folder exists but holds no `aiprojman.db` → not a project; keep walking up. Test in Task 1.
- Two connections open the same database at once (CLI + UI) → WAL mode and a busy timeout are set, so readers don't block on the writer. Test in Task 2 (`PRAGMA journal_mode` is `wal`).
- Deleting a goal that has children, or pointing `parent_id` at a missing goal → SQLite enforces foreign keys (`PRAGMA foreign_keys=ON` on every connection). Test in Task 2.
- A model change without a migration → caught by the compare test in Task 2.

---

### Task 1: Find the project database

**Files:**
- Create: `src/aiprojman/db.py`
- Test: `tests/test_db.py`

**Interfaces:**
- Produces:
  - `db.DATABASE_PATH: pathlib.PurePath = pathlib.PurePath(".aiprojman", "aiprojman.db")`
  - `class db.ProjectNotFoundError(Exception)`, message `f"no aiprojman project found in {start} or any parent folder"`
  - `db.find_database(start: pathlib.Path) -> pathlib.Path`: absolute path of the database file.

- [ ] **Step 1: Write the failing tests** (`class TestFindDatabase`, all using `tmp_path`)

- `test_happy_path`: create `tmp_path/.aiprojman/aiprojman.db`; `find_database(tmp_path) == (tmp_path / ".aiprojman" / "aiprojman.db").resolve()`.
- `test_finds_project_from_nested_folder`: database in `tmp_path`, start from `tmp_path/a/b` → same path.
- `test_starts_from_folder_of_a_file`: start from `tmp_path/a/notes.txt` (file exists) → same path.
- `test_skips_folder_without_database_file`: `tmp_path/.aiprojman/aiprojman.db` exists and `tmp_path/a/.aiprojman/` exists empty; start from `tmp_path/a` → finds `tmp_path`'s database.
- `test_raises_when_no_project`: empty `tmp_path` → `pytest.raises(db.ProjectNotFoundError, match="no aiprojman project found")`. Note: real parents of `tmp_path` could contain a project only on a misconfigured machine; accept that.

- [ ] **Step 2: Run tests to verify they fail**

Run: `poetry run pytest tests/test_db.py -v`
Expected: FAIL, `cannot import name 'db'`.

- [ ] **Step 3: Implement `find_database` in `src/aiprojman/db.py`**

Resolve `start`; if it is a file, use its parent; check that folder and each of `.parents` for `folder / DATABASE_PATH` being a file.

- [ ] **Step 4: Run tests**

Run: `poetry run pytest -v`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add src/aiprojman/db.py tests/test_db.py
git commit -m "feat: find the project database"
```

### Task 2: Goal model, migrations, open and upgrade

**Files:**
- Modify: `pyproject.toml`, `poetry.lock` (dependency swap via `poetry remove peewee peewee-migrate && poetry add sqlalchemy alembic`)
- Create: `src/aiprojman/models.py`
- Create: `src/aiprojman/migrations/__init__.py` (empty), `env.py`, `script.py.mako`, `versions/0001_create_goal.py`
- Modify: `src/aiprojman/db.py`
- Modify: `AGENTS.md` (Commands: how to generate a migration)
- Test: `tests/test_models.py`, `tests/test_db.py`

**Interfaces:**
- Consumes: `db.DATABASE_PATH` (Task 1).
- Produces:
  - `models.Base(sqlalchemy.orm.DeclarativeBase)`
  - `class models.Status(enum.StrEnum)`: `TODO = "todo"`, `DOING = "doing"`, `DONE = "done"`
  - `class models.Goal(Base)`, table `goal`: `id: Mapped[int]` (primary key), `parent_id: Mapped[int | None]` (FK `goal.id`), `title: Mapped[str]` (not null), `description: Mapped[str]` (not null, default `""`), `status: Mapped[Status]` (stored as text, default `Status.TODO`), `rank: Mapped[int]` (not null), `pruned_at: Mapped[datetime.datetime | None]`, `created_at: Mapped[datetime.datetime]` (default now), `updated_at: Mapped[datetime.datetime]` (default now, updated on change). Timestamps are naive UTC (`datetime.now(UTC).replace(tzinfo=None)`), because SQLite drops time zones.
  - `db.alembic_config(engine: sqlalchemy.Engine) -> alembic.config.Config`: `script_location = "aiprojman:migrations"`, the engine passed via `config.attributes["engine"]`.
  - `db.open_database(path: pathlib.Path) -> sqlalchemy.Engine`: creates the SQLite file if missing (parent folder must exist), sets per-connection pragmas `journal_mode=WAL`, `busy_timeout=5000`, `foreign_keys=ON` (SQLAlchemy `connect` event), runs `alembic.command.upgrade(config, "head")`, returns the engine.
  - `env.py` uses `render_as_batch=True` and `target_metadata = models.Base.metadata`; online mode only (offline SQL generation not needed).

- [ ] **Step 1: Write the failing tests**

`tests/test_db.py`, `class TestOpenDatabase` (database at `tmp_path / "aiprojman.db"`; "current revision" read via `alembic.runtime.migration.MigrationContext.configure(connection).get_current_revision()`, "head" via `alembic.script.ScriptDirectory.from_config(db.alembic_config(engine)).get_current_head()`):
- `test_happy_path`: fresh file → current revision == head == `"0001"`.
- `test_upgrades_older_database`: open, `alembic.command.downgrade(db.alembic_config(engine), "base")`, dispose, open again → current revision == head.
- `test_enables_wal_and_foreign_keys`: on a connection, `PRAGMA journal_mode` → `"wal"`, `PRAGMA foreign_keys` → `1`.
- `test_models_match_migrations`: after open, `alembic.autogenerate.compare_metadata(MigrationContext.configure(connection), models.Base.metadata) == []`.

`tests/test_models.py`, `class TestGoal`:
- `test_happy_path`: open a database, add a root goal and a child (`parent_id` = root id) with every field set (`description="**md**"`, `status=models.Status.DOING`, `rank=3`, `pruned_at` set), commit, load the child in a new `sqlalchemy.orm.Session` → every field equals what was saved; `created_at` and `updated_at` are set.
- `test_defaults`: a goal with only `title` and `rank` → `description == ""`, `status is models.Status.TODO`, `pruned_at is None`, `parent_id is None`.
- `test_rejects_missing_parent`: `parent_id=999` → commit raises `sqlalchemy.exc.IntegrityError`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `poetry run pytest tests/test_db.py tests/test_models.py -v`
Expected: FAIL, `models` / `open_database` missing.

- [ ] **Step 3: Swap dependencies**

Run: `poetry remove peewee peewee-migrate && poetry add sqlalchemy alembic`
Expected: both added, `poetry.lock` updated.

- [ ] **Step 4: Implement models, the Alembic environment, and `open_database`/`alembic_config`**

Generate `versions/0001_create_goal.py` with Alembic's autogenerate against an empty database (`alembic.command.revision(config, "create goal", autogenerate=True, rev_id="0001")`), then review it: one `create_table("goal", ...)` with the FK, nothing else. Make it pass pyright strict. Add the same generation snippet to `AGENTS.md` under Commands as "New migration".

- [ ] **Step 5: Run all checks**

Run: `poetry run ruff format && poetry run ruff check && poetry run pyright && poetry run pytest -v`
Expected: all clean, all PASS.

- [ ] **Step 6: Commit**

```bash
git add pyproject.toml poetry.lock AGENTS.md src/aiprojman/models.py src/aiprojman/migrations src/aiprojman/db.py tests/test_db.py tests/test_models.py
git commit -m "feat: add goal model and in-package migrations"
```
