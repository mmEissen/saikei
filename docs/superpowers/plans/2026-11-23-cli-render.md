# CLI Render Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `aiprojman list [--all]` prints goals in priority order with a renumbered rank; `aiprojman show ID` prints one goal as markdown.

**Architecture:** `core.list_goals` / `core.get_goal` return frozen dataclasses (no ORM objects leave core); `cli.py` formats them as text.

**Tech Stack:** Python 3.14, click, SQLAlchemy 2, pytest, pyright strict.

**Spec:** `docs/superpowers/specs/2026-11-23-cli-render-design.md`

## Global Constraints

- Priority order: stored `rank` ascending (lower = higher priority), ties by `id` ascending.
- Shown rank: dense rank over the shown goals, 0 = highest, equal stored rank → equal shown rank.
- Default list: status `todo` and `doing`; `--all` adds `done`. Pruned goals (`pruned_at` set) never shown, also not as children in `show`.
- Table columns separated by two spaces; RANK, ID, PARENT right-aligned; STATUS, TITLE left-aligned; widths = max(header, values); PARENT `-` for the root.
- `show` layout exactly as in the spec; empty goal text → `(none)`; no parent → `Parent: -`; no children → `Children: -`.
- Errors: missing ID exit 1 (`goal N does not exist`), non-numeric ID exit 2, no project exit 1 (existing `_open_project` helper).
- Import modules, not names; strict typing; test class per public function; arrange/act/assert.
- Before every commit: `poetry run ruff format && poetry run ruff check && poetry run pyright && poetry run pytest` all pass.

## Review Focus

- Ties: two goals with equal stored rank get the same shown rank, and the next distinct rank is +1 (dense, not 0,1,1,3). Test in Task 1.
- `list` when every goal is done → prints `No goals to show.` (no empty table). Test in Task 2.
- Titles with different lengths → columns stay aligned; no trailing whitespace on any line. Test in Task 2 (exact text).
- Pruned child of a shown goal → left out of `show`'s children line. Test in Task 1.
- `show` of a done or pruned goal by ID → still shown (status says so); filters apply only to `list`. Test in Task 1.

---

### Task 1: `list_goals` and `get_goal` in core

**Files:**
- Modify: `src/aiprojman/core.py`
- Test: `tests/test_core.py`

**Interfaces:**
- Consumes: `models.Goal`, `models.Status`, `core.GoalNotFoundError`, existing test helpers `project_engine`, `_root_id`, `_update`.
- Produces:
  - `@dataclasses.dataclass(frozen=True) class core.GoalView`: `rank: int` (shown rank), `id: int`, `status: models.Status`, `title: str`, `parent_id: int | None`
  - `@dataclasses.dataclass(frozen=True) class core.GoalDetails`: `id: int`, `title: str`, `goal: str`, `status: models.Status`, `parent_id: int | None`, `parent_title: str | None`, `children: tuple[int, ...]` (priority order, pruned left out)
  - `core.list_goals(engine: sqlalchemy.Engine, include_done: bool = False) -> list[core.GoalView]`
  - `core.get_goal(engine: sqlalchemy.Engine, goal_id: int) -> core.GoalDetails` (raises `GoalNotFoundError`)

- [ ] **Step 1: Write the failing tests** (project from `init_project(tmp_path, "Root")`; then `A = create_goal(root, "A")`, `B = create_goal(root, "B")` → stored ranks A -2, B -1, Root 0)

`class TestListGoals`:
- `test_happy_path`: `[(v.rank, v.id, v.title, v.parent_id) for v in list_goals(engine)] == [(0, A, "A", root), (1, B, "B", root), (2, root, "Root", None)]`.
- `test_hides_done_by_default`: `_update(engine, "A", status=DONE)` → titles `["B", "Root"]`, ranks `[0, 1]`; with `include_done=True` → titles `["A", "B", "Root"]`.
- `test_hides_pruned`: `_update(engine, "A", pruned_at=...)` → `"A"` not in titles, also with `include_done=True`.
- `test_dense_rank_for_ties`: `_update` A and B to rank `-5` → shown ranks `[0, 0, 1]`, ids `[A, B, root]` (tie ordered by id).

`class TestGetGoal`:
- `test_happy_path`: `create_goal(engine, A, "C", "Do C")` → `get_goal(engine, C) == GoalDetails(id=C, title="C", goal="Do C", status=TODO, parent_id=A, parent_title="A", children=())`.
- `test_root_with_children`: `get_goal(engine, root)` → `parent_id is None`, `parent_title is None`, `children == (A, B)`.
- `test_leaves_out_pruned_children`: prune `"A"` → root's `children == (B,)`.
- `test_shows_done_goal`: mark A done → `get_goal(engine, A).status is DONE`.
- `test_raises_for_missing_goal`: `pytest.raises(core.GoalNotFoundError)` for `999`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `poetry run pytest tests/test_core.py -q`
Expected: FAIL, `list_goals` / `get_goal` missing.

- [ ] **Step 3: Implement in `src/aiprojman/core.py`**

Plain `sqlalchemy.orm.Session` (read-only, no write lock). `list_goals`: one query filtered and ordered as in Global Constraints, then compute the dense rank in Python while iterating.

- [ ] **Step 4: Run tests**

Run: `poetry run pytest -q`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add src/aiprojman/core.py tests/test_core.py
git commit -m "feat: add list_goals and get_goal to core"
```

### Task 2: `aiprojman list` and `aiprojman show`

**Files:**
- Modify: `src/aiprojman/cli.py`
- Test: `tests/test_cli.py`

**Interfaces:**
- Consumes: `core.list_goals`, `core.get_goal`, `core.GoalView`, `core.GoalDetails`, `core.GoalNotFoundError`, `cli._open_project`, test fixtures `project`, `in_tmp_path`.
- Produces: commands `list [--all]` and `show ID`.

- [ ] **Step 1: Write the failing tests** (project fixture's root is `Test` with id 1; arrange via `invoke(["branch", "1", "A"])`, `invoke(["branch", "1", "Bee"])` → ids 2, 3)

`class TestList`:
- `test_happy_path`: output exactly
  ```
  RANK  ID  STATUS  TITLE  PARENT
     0   2  todo    A           1
     1   3  todo    Bee         1
     2   1  todo    Test        -
  ```
  (with trailing newline; no trailing spaces on any line).
- `test_all_includes_done`: mark goal 2 done through `core` + session (`_update`-style helper in the test), `list` hides it; `list --all` shows it at rank 0.
- `test_nothing_to_show`: mark all three done → output `"No goals to show.\n"`, exit 0.
- `test_fails_outside_project`: exit 1, `run \`aiprojman init\` first`.

`class TestShow`:
- `test_happy_path`: `branch 2 "C" --goal "Do C"` (id 4), `show 4` → exactly
  ```
  # C (#4)

  Status: todo
  Parent: #2 A
  Children: -

  ## Root goal

  Do C
  ```
- `test_root_without_goal_text`: `show 1` → contains `"Parent: -\n"`, `"Children: #2, #3\n"`, ends with `"## Root goal\n\n(none)\n"`.
- `test_missing_goal`: `show 99` → exit 1, `goal 99 does not exist`.
- `test_rejects_non_numeric_id`: `show abc` → exit 2.

- [ ] **Step 2: Run tests to verify they fail**

Run: `poetry run pytest tests/test_cli.py -q`
Expected: FAIL, `No such command 'list'` / `'show'`.

- [ ] **Step 3: Implement in `src/aiprojman/cli.py`**

`list` is a Python builtin: name the function `list_` with `@main.command(name="list")`. Formatting helpers `_format_table(views: list[core.GoalView]) -> str` and `_format_goal(details: core.GoalDetails) -> str` (private, pure). Dispose the engine in `finally`.

- [ ] **Step 4: Run all checks and try it**

Run: `poetry run ruff format && poetry run ruff check && poetry run pyright && poetry run pytest -q`
Expected: all clean, all PASS.
Manual in a scratch folder: `init "Root"`, a few `branch` calls, `list`, `list --all`, `show 1`, `show 99`.

- [ ] **Step 5: Commit**

```bash
git add src/aiprojman/cli.py tests/test_cli.py
git commit -m "feat: add aiprojman list and show commands"
```
