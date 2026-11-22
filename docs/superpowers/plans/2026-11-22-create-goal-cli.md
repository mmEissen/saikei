# Create Goal (CLI) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `aiprojman branch PARENT_ID TITLE [--goal TEXT]` creates a sub-goal directly above its parent.

**Architecture:** `core.create_goal` owns placement and refusals; `cli.py` wraps it. Field `Goal.description` becomes `Goal.goal` via migration `0002`.

**Tech Stack:** Python 3.14, click, SQLAlchemy 2, Alembic, pytest, pyright strict.

**Spec:** `docs/superpowers/specs/2026-11-22-create-goal-cli-design.md`

## Global Constraints

- Rank: lower = higher priority, equal = tied; root starts at 0; ranks may go negative.
- New goal: `status=TODO`, `rank = parent.rank - 1` after every goal with `rank < parent.rank` moved to `rank - 1`.
- CLI refusals: `click.ClickException` (exit 1). Empty title: `click.BadParameter` (exit 2). No project: `"{error} — run \`aiprojman init\` first"` (exit 1), same as `ui`.
- Migrations are generated with the AGENTS.md "New migration" command, then reviewed and cleaned (ruff, pyright).
- Import modules, not names; strict typing; test class per public function; arrange/act/assert.
- Before every commit: `poetry run ruff format && poetry run ruff check && poetry run pyright && poetry run pytest` all pass.

## Review Focus

- Goals with tied ranks above the parent → still tied after a branch; all other goals keep their relative order. Test in Task 2.
- Refusal after partial work → no rank shift persisted (one transaction). Test in Task 2.
- Existing project databases at `0001` with goals → upgrade keeps the text in `goal`. Test in Task 1.
- `tests/test_db.py` batch-migration test hard-codes revision `"0002"`, which now collides with the real `0002` → derive its `down_revision` from the shipped head. Task 1.
- Non-numeric `PARENT_ID` (`aiprojman branch abc X`) → click usage error, exit 2. Test in Task 3.

---

### Task 1: Rename `description` to `goal`

**Files:**
- Modify: `src/aiprojman/models.py`, `src/aiprojman/core.py` (`init_project` parameter `description` → `goal`), `tests/test_models.py`, `tests/test_core.py`, `tests/test_db.py`
- Create: `src/aiprojman/migrations/versions/0002_rename_description_to_goal.py`

**Interfaces:**
- Produces: `models.Goal.goal: Mapped[str]` (default `""`); `core.init_project(folder, title, goal: str = "")`; migration revision `"0002"`.

- [ ] **Step 1: Update tests to the new name and add the migration test**

- Replace `description` with `goal` in `tests/test_models.py` and `tests/test_core.py`.
- `tests/test_db.py`: `TestOpenDatabase.test_happy_path` expects `"0002"`; the batch-migration test's script gets `revision = "test_rebuild"` and `down_revision` = the shipped head (read via `ScriptDirectory`), and its assertion expects `"test_rebuild"`.
- New `TestOpenDatabase.test_upgrade_keeps_goal_text`: open, downgrade to `"0001"`, insert a row with raw SQL into `goal (title, description, status, rank, created_at, updated_at)` with `description='keep me'`, dispose, open again → `SELECT goal FROM goal` returns `'keep me'`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `poetry run pytest -q`
Expected: FAIL (`goal` attribute unknown, head is `0001`).

- [ ] **Step 3: Rename in `models.py` and `core.py`, generate and clean migration `0002`**

Generate with `rev_id="0002"`. Autogenerate sees a drop + add, so rewrite the body to a batch `alter_column("description", new_column_name="goal")` (and the reverse in `downgrade`) to keep data.

- [ ] **Step 4: Run all checks**

Run: `poetry run ruff format && poetry run ruff check && poetry run pyright && poetry run pytest -q`
Expected: all clean, all PASS.

- [ ] **Step 5: Commit**

```bash
git add src/aiprojman tests
git commit -m "refactor: rename goal description to goal"
```

### Task 2: `core.create_goal`

**Files:**
- Modify: `src/aiprojman/core.py`
- Test: `tests/test_core.py`

**Interfaces:**
- Consumes: `models.Goal`, `models.Status`, `core.init_project`, `core.open_project`.
- Produces:
  - `class core.GoalNotFoundError(Exception)` (`f"goal {goal_id} does not exist"`)
  - `class core.GoalPrunedError(Exception)` (`f"goal {goal_id} is pruned"`)
  - `class core.GoalDoneError(Exception)` (`f"goal {goal_id} is done; a done goal cannot get new sub-goals"`)
  - `class core.EmptyTitleError(ValueError)` (`"title must not be empty"`)
  - `core.create_goal(engine: sqlalchemy.Engine, parent_id: int, title: str, goal: str = "") -> int`
  - `core.init_project` raises `EmptyTitleError` for empty/blank titles before touching the disk.

- [ ] **Step 1: Write the failing tests** (`class TestCreateGoal`, project from `core.init_project(tmp_path, "Root")`, root id via query)

- `test_happy_path`: `create_goal(engine, root_id, "Child", "Do it")` → returned id's goal has `parent_id == root_id`, title, goal text, `status is TODO`, `rank == -1`; root rank stays `0`.
- `test_places_directly_above_parent_keeping_order`: from root (rank 0) create A, then B (both from root), then C from A. Expected ranks: A `-2`, B `-1`, C `-3`, root `0`, so titles sorted by rank are `["C", "A", "B", "Root"]`.
- `test_keeps_ties`: create A and B from root, set both to rank `-5` in a session, then create C from root → A and B still have equal ranks, both lower than C's, and C's rank is `-1`.
- `test_refuses_missing_parent`: `GoalNotFoundError`, goal count unchanged.
- `test_refuses_pruned_parent`: set `pruned_at` on a child, branch from it → `GoalPrunedError`, all ranks unchanged.
- `test_refuses_done_parent`: set child status DONE → `GoalDoneError`, all ranks unchanged.
- `test_refuses_empty_title`, parametrized `""` / `"   "` → `EmptyTitleError`.

`TestInitProject.test_refuses_empty_title`: parametrized `""` / `"   "` → `EmptyTitleError`, no `.aiprojman` folder.

- [ ] **Step 2: Run tests to verify they fail**

Run: `poetry run pytest tests/test_core.py -q`
Expected: FAIL, `create_goal` / errors missing.

- [ ] **Step 3: Implement**

One session/transaction: load parent (`session.get`), refuse, `UPDATE goal SET rank = rank - 1 WHERE rank < :parent_rank`, insert child, commit. Title check first.

- [ ] **Step 4: Run tests**

Run: `poetry run pytest -q`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add src/aiprojman/core.py tests/test_core.py
git commit -m "feat: add create_goal to core"
```

### Task 3: `aiprojman branch`

**Files:**
- Modify: `src/aiprojman/cli.py`
- Test: `tests/test_cli.py`

**Interfaces:**
- Consumes: `core.create_goal`, `core.open_project`, the four core errors, `db.ProjectNotFoundError`.
- Produces: `aiprojman branch PARENT_ID TITLE [--goal TEXT]` printing the new id; `init` maps `core.EmptyTitleError` to `click.BadParameter` (the CLI-side title callback is removed).

- [ ] **Step 1: Write the failing tests** (`class TestBranch`, using the `project` fixture; root id is `1`)

- `test_happy_path`: `["branch", "1", "Child", "--goal", "Do it"]` → exit 0, output `"2\n"`.
- `test_refuses_missing_parent`: `["branch", "99", "X"]` → exit 1, output contains `does not exist`.
- `test_rejects_empty_title`: `["branch", "1", ""]` → exit 2.
- `test_rejects_non_numeric_parent`: `["branch", "abc", "X"]` → exit 2.
- `test_fails_outside_project` (`in_tmp_path` only) → exit 1, contains `run \`aiprojman init\` first`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `poetry run pytest tests/test_cli.py -q`
Expected: FAIL, `No such command 'branch'`.

- [ ] **Step 3: Implement**

Shared helper `_open_project() -> sqlalchemy.Engine` used by `ui` and `branch` (maps `ProjectNotFoundError`). `branch`: `PARENT_ID` `type=int`; map `GoalNotFoundError`/`GoalPrunedError`/`GoalDoneError` → `ClickException`, `EmptyTitleError` → `BadParameter(str(error), param_hint="TITLE")`. Dispose the engine.

- [ ] **Step 4: Run all checks and try it**

Run: `poetry run ruff format && poetry run ruff check && poetry run pyright && poetry run pytest -q`
Expected: all clean, all PASS.
Manual in a scratch folder: `init "Root"`, `branch 1 "A"` → `2`, `branch 2 "B"` → `3`, `branch 99 X` → error.

- [ ] **Step 5: Commit**

```bash
git add src/aiprojman/cli.py tests/test_cli.py
git commit -m "feat: add aiprojman branch command"
```
