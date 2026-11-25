# Details Section Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Each branch gets a markdown Details field, editable in CLI and UI. It renders in the panel, and repo links open in VS Code.

**Architecture:** New `details` column through the same layers as `goal` (model → core → CLI / web). The web layer renders markdown on the server with markdown-it-py and rewrites relative links into htmx posts to a new `POST /open` route that runs `code <file>`. The panel toggles between the rendered view and a textarea in `page.js`.

**Tech Stack:** Python 3.14, SQLAlchemy + Alembic, click, Flask + Jinja + htmx, markdown-it-py, pytest + Playwright.

**Spec:** `docs/superpowers/specs/2026-11-25-details-section-design.md`

## Global Constraints

- Commands: tests `uv run pytest`, lint `uv run ruff format && uv run ruff check`, types `uv run pyright`. All green before each commit.
- Follow `rules/general.md` and `rules/python.md`.
- `details`: `str`, default `""`, non-null, `server_default=""`.
- Migration `0006` adds the column only and keeps the `change` table (no rows change).
- Markdown: markdown-it-py, CommonMark preset, `html` off.
- `POST /open` only; restricted to files inside the project root (folder holding `.bonsai/`); goes through the existing `_guard_request`.
- `bonsai show` prints `## Details` only when details are not empty.

## Review Focus

- Details containing `<script>` or other raw HTML: shown as text, never executed. (Task 3 test `test_escapes_raw_html`.)
- Link path with `..` or a symlink leading outside the project: refused with 404. (Task 4 test `test_refuses_path_outside_root`.)
- Undo of a change recorded before migration 0006 (image without `details`): replays without error. (Task 1 test `test_undo_of_pre_migration_change`.)
- Blur from the details textarea with no change: still returns to the rendered view. (Task 5 browser test `test_details_blur_without_change_renders`.)
- Closing the page while editing details: text is saved (pagehide handler includes `.details-field`). (Task 5: covered by adding `.details-field` to the pagehide selector; asserted in `test_details_saved_on_reload`.)

---

### Task 1: Model, migration, core

**Files:**
- Modify: `src/saikei/models.py` (Branch, next to `goal` at line 50)
- Create: `src/saikei/migrations/versions/0006_branch_details.py` (generate per AGENTS.md with `rev_id="0006"`, message `"branch details"`, then clean up)
- Modify: `src/saikei/core.py` (`BranchDetails` ~line 854, `get_branch` ~line 985, new function after `edit_goal` ~line 1041)
- Test: `tests/test_core.py`, `tests/test_db.py`, `tests/test_history.py`

**Interfaces:**
- Produces: `models.Branch.details: Mapped[str]`; `core.BranchDetails.details: str`; `core.edit_details(engine: sqlalchemy.Engine, branch_id: int, details: str, *, append: bool = False) -> None`, which raises `BranchNotFoundError` / `BranchPrunedError`. With `append=True`, the result is `old + "\n\n" + details` when `old` is non-empty, else `details`. Write session label `f"details #{branch_id}"`.

- [ ] **Step 1: Write failing tests**

`tests/test_core.py`, new `class TestEditDetails` mirroring `TestEditGoal`:
```python
def test_happy_path(self, project_engine, tree):
    core.edit_details(project_engine, tree["A"], "line 1\nline 2")
    assert core.get_branch(project_engine, tree["A"]).details == "line 1\nline 2"


def test_default_empty(self, project_engine, tree):
    assert core.get_branch(project_engine, tree["A"]).details == ""


def test_append_to_empty(self, project_engine, tree):
    core.edit_details(project_engine, tree["A"], "first", append=True)
    assert core.get_branch(project_engine, tree["A"]).details == "first"


def test_append_adds_blank_line(self, project_engine, tree):
    core.edit_details(project_engine, tree["A"], "first")
    core.edit_details(project_engine, tree["A"], "second", append=True)
    assert core.get_branch(project_engine, tree["A"]).details == "first\n\nsecond"


def test_refuses_missing(self, project_engine):
    with pytest.raises(core.BranchNotFoundError):
        core.edit_details(project_engine, 999, "X")


def test_refuses_pruned(self, project_engine, tree):
    _update(project_engine, "A", pruned_at=datetime.datetime(2026, 11, 24))
    with pytest.raises(core.BranchPrunedError):
        core.edit_details(project_engine, tree["A"], "X")
```
`tests/test_history.py`: add `"details": lambda engine: core.edit_details(engine, 2, "ctx")` to `_ACTIONS` (round-trip undo/redo is then covered).

`tests/test_db.py`: `test_upgrade_adds_empty_details`: build a database at revision 0005 (follow `test_upgrade_keeps_goal_text`), insert a branch, open with `db.open_database`, and assert `details == ""`. Then `test_undo_of_pre_migration_change`: at 0005 record a goal edit through the history, upgrade, call `core.undo`, and assert the goal is restored and `details == ""`. `test_models_match_migrations` must stay green.

- [ ] **Step 2: Run, expect FAIL**

Run: `uv run pytest tests/test_core.py::TestEditDetails tests/test_history.py tests/test_db.py -n0`
Expected: FAIL (`edit_details` / `details` missing).

- [ ] **Step 3: Implement** the column, migration 0006 (`op.add_column` with `server_default=""`; downgrade drops it; no `DELETE FROM change`), `BranchDetails.details`, `get_branch`, and `edit_details` (same shape as `edit_goal`).

- [ ] **Step 4: Run, expect PASS**

Run: `uv run pytest tests/test_core.py tests/test_history.py tests/test_db.py`
Expected: PASS.

- [ ] **Step 5: Commit** `feat: branch details in model and core`

### Task 2: CLI and skill docs

**Files:**
- Modify: `src/saikei/cli.py` (`_format_branch` ~line 416, `edit` group ~line 437, new command after `edit_goal`)
- Modify: `src/saikei/claude_plugin/skills/using-bonsai/SKILL.md`
- Test: `tests/test_cli.py` (new `class TestEditDetails` next to `TestEditGoal`; show tests)

**Interfaces:**
- Consumes: `core.edit_details`, `core.BranchDetails.details` (Task 1).
- Produces: `bonsai edit details ID TEXT [--append]`.

- [ ] **Step 1: Write failing tests** (follow `TestEditGoal`'s runner style):
- `test_sets_details`: `edit details 2 "ctx"` exits 0 with empty output; `core.get_branch(...).details == "ctx"`.
- `test_append`: after `edit details 2 "a"`, `edit details 2 "b" --append` → details `"a\n\nb"`.
- `test_missing_branch`: `edit details 99 x` exits 1 and output contains the not-found message.
- show: `test_show_omits_empty_details`: `"## Details" not in output`. `test_show_details`: after setting `"ctx"`, output ends with `"## Goal\n\n(none)\n\n## Details\n\nctx"` (adjust to how output ends today; Details comes after Goal, separated by a blank line).

- [ ] **Step 2: Run, expect FAIL**: `uv run pytest tests/test_cli.py -n0 -k "Details or show"`

- [ ] **Step 3: Implement.** `edit details` takes `--append` (`is_flag=True`, help: "Add TEXT after the existing details, separated by a blank line."). Docstring: "Set the details of branch ID to TEXT (markdown; may be empty or span lines)." Change the `edit` group docstring to "Change a branch's title, goal or details text." In SKILL.md: add `bonsai edit details ID TEXT [--append]` to Commands; add a Concepts bullet: "**Goal and details:** the goal says why, in a line or two; details hold context, decisions and links to documents (repo-relative paths such as `docs/superpowers/specs/…`), as markdown". Under "free" add `bonsai edit details ID TEXT --append`; under "Ask the user first" add `bonsai edit details` (without `--append`).

- [ ] **Step 4: Run, expect PASS**: `uv run pytest tests/test_cli.py tests/test_plugin.py`

- [ ] **Step 5: Commit** `feat: bonsai edit details and details in show`

### Task 3: Markdown rendering

**Files:**
- Modify: `pyproject.toml` (`uv add markdown-it-py`)
- Create: `src/saikei/markdown.py`
- Modify: `src/saikei/web.py` (register filter in `create_app`)
- Test: `tests/test_markdown.py`

**Interfaces:**
- Produces: `saikei.markdown.render(text: str) -> markupsafe.Markup`; Jinja filter `markdown` (`app.add_template_filter(markdown.render, "markdown")`).

- [ ] **Step 1: Write failing tests** in `tests/test_markdown.py` (parse the output with `html.parser` or assert on substrings):
- `test_renders_basic`: `render("# H\n\n- a")` contains `<h1>H</h1>` and `<li>a</li>`.
- `test_escapes_raw_html`: `render("<script>alert(1)</script>")` has no `<script` and contains `&lt;script&gt;`.
- `test_repo_link_posts_to_open`: `render("[s](docs/x.md#L4)")` has an `<a>` with `href="docs/x.md"`, `hx-post="/open"`, `hx-vals='{"path": "docs/x.md"}'` (JSON, attribute-escaped), and `hx-swap="none"`.
- `test_web_link_new_tab`: `render("[g](https://example.com)")` has `target="_blank"` and `rel="noopener"`, and no `hx-post`.
- `test_unsupported_links_plain`: for `"[a](/etc/passwd)"`, `"[a](file:///x)"`, `"[a](javascript:alert(1))"`, the output has no `<a` and contains the link text `a`.
- `test_anchor_only_plain`: `"[a](#x)"` → no `<a`.

- [ ] **Step 2: Run, expect FAIL**: `uv run pytest tests/test_markdown.py -n0`

- [ ] **Step 3: Implement** `render`. Use one module-level `MarkdownIt("commonmark", {"html": False})`. Override the `link_open` / `link_close` renderer rules: classify the href as web (`http`, `https`, `mailto` scheme), repo (no scheme, does not start with `/` or `#`; strip `#…` and `?…`), or other. For "other", render neither tag, only the inner text. Keep the classification of each `link_open` on a stack (or in the token's `meta`) so the matching `link_close` knows whether to emit `</a>`. Return `markupsafe.Markup(html)`.

- [ ] **Step 4: Run, expect PASS**: `uv run pytest tests/test_markdown.py && uv run pyright`

- [ ] **Step 5: Commit** `feat: render details markdown with repo links`

### Task 4: Open route

**Files:**
- Modify: `src/saikei/web.py` (route in `create_app`)
- Test: `tests/test_web.py` (new `class TestOpen`)

**Interfaces:**
- Produces: `POST /open` (form `path`). `204` on success. `404` when outside the root or not a file. `422` + `save_status.html` with an error when `code` is missing or fails. Uses `shutil.which("code")` and `subprocess.run([code, str(file)], capture_output=True, text=True, timeout=10, check=False)`. Project root = `database.parent.parent`.

- [ ] **Step 1: Write failing tests** (client `web.create_app(database).test_client()`, headers `HTMX`; fake `subprocess.run` and `shutil.which` with `monkeypatch` on `web.subprocess` / `web.shutil`, recording the calls):
- `test_opens_file`: create `database.parent.parent / "docs" / "x.md"`, POST `path=docs/x.md` → 204, and `run` was called with `[<code path>, str(resolved file)]`.
- `test_refuses_path_outside_root`: `path=../outside.md` (file created in `tmp_path.parent`… or a symlink inside the root pointing outside) → 404, `run` not called.
- `test_refuses_missing_and_directory`: `path=nope.md` → 404; `path=docs` → 404.
- `test_get_not_allowed`: GET `/open?path=docs/x.md` → 405.
- `test_needs_htmx`: POST without `HTMX` → 403.
- `test_code_missing`: `which` returns `None` → 422 and the body contains "`code` command not found".
- `test_code_fails`: `run` returns code 1 with stderr `"boom"` → 422 and the body contains `boom`.

- [ ] **Step 2: Run, expect FAIL**: `uv run pytest tests/test_web.py::TestOpen -n0`

- [ ] **Step 3: Implement** the route. Resolve with `(root / path).resolve()`, then check `is_relative_to(root.resolve())` and `is_file()`. Error message for a missing `code`: "VS Code `code` command not found".

- [ ] **Step 4: Run, expect PASS**: `uv run pytest tests/test_web.py`

- [ ] **Step 5: Commit** `feat: open repo files in VS Code from the UI`

### Task 5: Panel UI

**Files:**
- Modify: `src/saikei/templates/branch.html` (new section after Goal, line 53)
- Modify: `src/saikei/web.py` (new `POST /branches/<int:branch_id>/details`, like `save_goal`)
- Modify: `src/saikei/static/page.js` (toggle; pagehide selector line 275; grow selector lines 299/302)
- Modify: `src/saikei/static/page.css`
- Test: `tests/test_web.py`, `tests/test_browser.py`

**Interfaces:**
- Consumes: `core.edit_details`, the `markdown` filter (Task 3), `POST /open` (Task 4).
- Produces: markup: `<section class="details">` holding `<h3>Details</h3>`, `<button type="button" class="edit-details" aria-label="Edit details">✎</button>`, `<div class="details-view">{{ branch.details | markdown }}</div>`, and a hidden `<textarea class="details-field" name="details" aria-label="Details" hx-post="/branches/{{ branch.id }}/details" hx-trigger="{{ autosave }}" hx-target="#save-status">`.

- [ ] **Step 1: Write failing tests**
`tests/test_web.py`:
- `test_details_rendered`: `_set(database, 2, details="**b** [s](docs/x.md)")`, GET `/branches/2` → contains `<strong>b</strong>` and `hx-post="/open"`, and the textarea holds the raw text.
- `test_save_details`: POST `/branches/2/details` `details=ctx` with `HTMX` → 200, and `core.get_branch(...).details == "ctx"`.

`tests/test_browser.py` (use existing helpers `_open_panel`, `_record_posts`, and a `_wait_for_details` like `_wait_for_goal`):
- `test_edit_details`: open panel 4. The textarea is hidden. Click `.edit-details`: textarea visible and focused. Type `"**hi**"`, press Tab (blur). Wait for details `"**hi**"` in the db; `.details-view strong` has text `hi`; textarea hidden.
- `test_details_blur_without_change_renders`: ✎, then blur with no typing → view visible, textarea hidden.
- `test_select_text_stays_rendered`: with details set, triple-click `.details-view` → textarea still hidden.
- `test_repo_link_posts_open`: details `[s](docs/x.md)`. Record posts, click the link → a POST to `/open` was made and the panel is still shown. (`code` is not run in tests: create no file, so the route answers 404; the test asserts only the request.)
- `test_details_saved_on_reload`: ✎, type `"x"`, reload → details `"x"` in the db.

- [ ] **Step 2: Run, expect FAIL**: `uv run pytest tests/test_web.py tests/test_browser.py -n0 -k details`

- [ ] **Step 3: Implement**
- Route `save_details`: same as `save_goal`, field `details`.
- `page.js`: clicking `.edit-details` hides `.details-view` and the button, shows the textarea, focuses it, and puts the cursor at the end. When the textarea loses focus, return to the rendered view by re-fetching the panel (`htmx.ajax("GET", "/branches/" + id, "#panel")`). If the blur triggered a save (value differs from the `defaultValue` it was rendered with), re-fetch after that request's `htmx:afterRequest`; otherwise re-fetch at once. Add `.details-field` to the pagehide and grow selectors.
- CSS: `.details-field` shares the goal field's styles; the ✎ button is small and sits beside the heading; `.details-view` is readable at `.9rem` (match `.goal-text`) and its links look like links.

- [ ] **Step 4: Run, expect PASS**: `uv run pytest` (full suite), then `uv run ruff format && uv run ruff check && uv run pyright`

- [ ] **Step 5: Look at it.** Scratch screenshot test (per AGENTS.md) of the panel with rendered details and in edit mode. Read the PNGs and check that the layout matches the goal section.

- [ ] **Step 6: Commit** `feat: details section in the branch panel`
