# Low Hanging Fruit Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Free-text CLI args may start with `-`, the session-start hook injects a slim context with the current focus, and a test caps skill and session-start size.

**Architecture:** #89 is click context settings in `cli.py`. #104 rebuilds `plugin.session_start_output` from cut sections of `using-bonsai/SKILL.md` plus a focus line read through a new `core.focus`. #102 is a budget test in `tests/test_plugin.py`.

**Tech Stack:** Python, click, SQLAlchemy, pytest.

**Spec:** `docs/superpowers/specs/2026-11-25-low-hanging-fruit-design.md`

## Global Constraints

- Hooks never fail and never print errors into the conversation; errors are logged.
- Tokens estimated as characters / 4; budgets = current size plus ~10% headroom, rounded.
- Section headings cut from the skill: `## What you may do without asking`, `## Which skill when`.
- Each branch gets `bonsai status ID doing` before its task and `done` after (#89, #104, #102).

## Review Focus

- Database file empty or corrupt at session start: output without the focus line, no exception (Task 2 test).
- No doing branch below the trunk: "nothing in progress" line (Task 2 test).
- A heading renamed in SKILL.md: the cut must fail loudly in tests, not inject nothing (Task 2 test).
- `--append` after a TEXT starting with `-` still sets append (Task 1 test).
- A misspelt option next to TEXT fails, not saved as text (Task 1 test).

---

### Task 1: #89 free-text args may start with `-`

**Files:**
- Modify: `src/saikei/cli.py` (`init`, `branch`, `edit title`, `edit goal`, `edit details`, `comment`, `reply`)
- Test: `tests/test_cli.py`

- [ ] **Step 1: Write failing tests** in a new `class TestDashText` using the `project` fixture:
  - parametrized over `["edit", "title", "2"]`, `["edit", "goal", "2"]`, `["edit", "details", "2"]`, `["branch", "1"]`, `["comment", "2"]` with text `"- item\n- b"`: exit code 0, and `core.show`/`bonsai show 2` (or the new branch / thread) contains `- item`.
  - `reply THREAD "-x"` exit 0.
  - `edit details 2 "- a" --append` after details `"x"`: details == `"x\n\n- a"`.
  - `edit details 2 "x" --apend`: exit code != 0, details unchanged.
  - `init "-Project"` in an empty folder: exit 0.
- [ ] **Step 2:** `uv run pytest tests/test_cli.py -k DashText -n0` → FAIL "No such option".
- [ ] **Step 3:** Add `context_settings={"ignore_unknown_options": True}` to each command's decorator listed above. Define it once as a module constant `_FREE_TEXT = {"ignore_unknown_options": True}`.
- [ ] **Step 4:** Rerun → PASS. Full `uv run pytest tests/test_cli.py`.
- [ ] **Step 5:** Commit `fix: accept free text starting with - (#89)`.

### Task 2: #104 slim session-start

**Files:**
- Modify: `src/saikei/core.py`, `src/saikei/plugin.py`, `src/saikei/claude_plugin/skills/using-bonsai/SKILL.md` (only if a heading needs to match; no wording change otherwise)
- Test: `tests/test_core.py`, `tests/test_plugin.py`

**Interfaces:**
- Produces: `core.focus(engine: sqlalchemy.Engine) -> tuple[int, str] | None` — id and title of `spans.focus_id`'s branch, None when there is none.
- Produces: `plugin.session_start_output(cwd: pathlib.Path) -> str | None` — unchanged signature.

- [ ] **Step 1: Failing core tests:** `database` fixture with no doing branch → `core.focus` is None; after `core.set_status` (existing API) of #4 C to doing → `(4, "C")`.
- [ ] **Step 2: Failing plugin tests** (replace `test_does_not_touch_database`; use `conftest.make_project` instead of `_make_project` where a real DB is needed):
  - `test_in_project`: context contains `What you may do without asking`, `Which skill when`, `bonsai:using-bonsai`, and not `## Commands` / `## Concepts`.
  - `test_focus`: C doing → context contains `Current focus: #4 C`.
  - `test_no_focus`: context contains `Nothing is in progress`.
  - `test_unreadable_database`: empty `.bonsai/bonsai.db` file (`_make_project`) → output not None, contains the rules, no `Current focus`.
  - `test_sections_exist`: each of the two headings appears in the SKILL.md body (cut helper raises if missing).
- [ ] **Step 3:** Run → FAIL.
- [ ] **Step 4: Implement.** `core.focus` with a plain `Session`, `spans.focus_id`, branch title. In `plugin.py`: `_section(body: str, heading: str) -> str` returns the heading and text up to the next `## ` heading, raising `ValueError` if missing. Output, joined by blank lines: intro paragraph (body text before the first `## `), focus line (`Current focus: #ID TITLE` or `Nothing is in progress.`; omitted if opening/reading fails — catch `Exception`, `_logger.exception`), the two sections, and `Load the bonsai:using-bonsai skill before running bonsai commands: it explains the tree and the commands.` Dispose the engine.
- [ ] **Step 5:** Rerun → PASS; `uv run pytest tests/test_plugin.py tests/test_core.py`.
- [ ] **Step 6:** Commit `feat: slim session-start context with current focus (#104)`.

### Task 3: #102 token budget test

**Files:**
- Test: `tests/test_plugin.py`

- [ ] **Step 1:** Measure current chars of the session-start `additionalContext` (from Task 2, with a focus) and each SKILL.md body.
- [ ] **Step 2:** Add `class TestTokenBudget`: `_BUDGETS: dict[str, int]` in tokens (session-start + each skill name), `_tokens(text) = len(text) // 4`; parametrized test asserts `_tokens(text) <= budget` with a message naming the item, its size and the budget. Another test asserts every skill in `_skill_files()` has a budget (new skills must get one).
- [ ] **Step 3:** Run → PASS. Temporarily lower one budget to check it fails with a readable message; restore.
- [ ] **Step 4:** Commit `test: token budget for skills and session-start (#102)`.

### Finish

- [ ] `uv run ruff format && uv run ruff check && uv run pyright && uv run pytest`.
- [ ] Bump the version in `pyproject.toml` (patch) per release rule only if the user wants a release.
