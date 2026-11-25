# Estimation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A branch carries an optional T-shirt size estimate (XS–XL), set by the AI via `bonsai edit estimate` or by the user in the panel, shown as a pie on every label and as letters in the CLI.

**Architecture:** Nullable enum column `branch.estimate` (undoable like other plan edits). Core exposes it on every view type that feeds a label. The label macro gets a fixed-width slot before the title; layout counts that slot. Panel gets a second popover menu next to the status square, sharing the status menu's JS.

**Tech Stack:** SQLAlchemy + Alembic, click, Flask + Jinja + htmx, Playwright, syrupy.

**Spec:** `docs/superpowers/specs/2026-11-25-estimation-design.md`

## Global Constraints

- Sizes, exact: `XS ≪ 1 hour ○`, `S ~ 1 hour ◔`, `M ~ 1 day ◑`, `L ~ 1 week ◕`, `XL ≫ 1 week ●`. Unestimated: `–` (en dash) in the UI, `-` in the CLI.
- Stored values lowercase (`xs`…`xl`), like `Status`.
- No `--estimate` on `bonsai branch`. No roll-up.
- Migration adds a column, changes no rows → keeps the `change` table.
- Run before each commit: `uv run ruff format && uv run ruff check && uv run pyright && uv run pytest`.

## Review Focus

1. Clicking an estimate item while a catch-up reload is pending (focus left the panel) must still apply: same trap the status menu had → browser test in Task 4.
2. Undo after setting/clearing an estimate restores the previous value, including "none" → core test in Task 1.
3. Upgrading an existing database leaves every branch unestimated and keeps undo history → db test in Task 1.
4. Bad input changes nothing: CLI `edit estimate 1 XXL` is a usage error; web POST `estimate=huge` is 422 → Tasks 2 and 4.
5. `–` and pies occupy the same width, so titles align → browser test in Task 3.

---

### Task 1: Model, migration, core

**Files:**
- Modify: `src/saikei/models.py` (new `Size`, `Branch.estimate`)
- Create: `src/saikei/migrations/versions/0009_branch_estimate.py` (generate per AGENTS.md, `rev_id="0009"`, message `"branch estimate"`, then clean up like `0006_branch_details.py`)
- Modify: `src/saikei/core.py` (`BranchView`, `BranchRef`, `BranchDetails`, `list_branches`, `get_branch`, `compost`, `compost_layout_nodes`, `tree_nodes`, new `edit_estimate`)
- Modify: `src/saikei/layout.py` (`Node.estimate`, `PlacedBranch.estimate`, passed through in `layout_tree`; no width change yet)
- Test: `tests/test_core.py`, `tests/test_db.py`, `tests/test_models.py`

**Interfaces:**
- Produces:
  - `models.Size(enum.StrEnum)`: `XS="xs"`, `S="s"`, `M="m"`, `L="l"`, `XL="xl"`; properties `label -> str` (`"XS"`), `pie -> str` (`"○"`…`"●"`), `time -> str` (`"≪1h"`, `"~1h"`, `"~1 day"`, `"~1 week"`, `"≫1 week"`).
  - `models.Branch.estimate: Mapped[Size | None]` (`sqlalchemy.Enum(Size, native_enum=False, values_callable=_enum_values)`, nullable).
  - `core.edit_estimate(engine, branch_id: int, estimate: models.Size | None) -> None`, label `f"estimate #{branch_id}"`, uses `_editable_branch` (raises `BranchNotFoundError`, `BranchPrunedError`).
  - Field `estimate: models.Size | None = None` (last, defaulted) on `core.BranchView`, `core.BranchRef`, `core.BranchDetails`, `layout.Node`, `layout.PlacedBranch`; filled everywhere these are built.

- [ ] **Step 1: Write failing tests**

```python
# test_models.py
def test_size_presentation() -> None:
    assert [(s.label, s.pie, s.time) for s in models.Size] == [
        ("XS", "○", "≪1h"), ("S", "◔", "~1h"), ("M", "◑", "~1 day"),
        ("L", "◕", "~1 week"), ("XL", "●", "≫1 week"),
    ]

# test_core.py
def test_edit_estimate_sets_and_clears(project_engine, tree) -> None:
    core.edit_estimate(project_engine, tree["A"], models.Size.M)
    assert core.get_branch(project_engine, tree["A"]).estimate is models.Size.M
    assert core.get_branch(project_engine, tree["Root"]).children[0].estimate is models.Size.M  # BranchRef
    assert {v.id: v.estimate for v in core.list_branches(project_engine)}[tree["A"]] is models.Size.M
    assert {n.id: n.estimate for n in core.tree_nodes(project_engine)}[tree["A"]] is models.Size.M
    core.edit_estimate(project_engine, tree["A"], None)
    assert core.get_branch(project_engine, tree["A"]).estimate is None

def test_undo_estimate_restores_previous(project_engine, tree) -> None:
    core.edit_estimate(project_engine, tree["A"], models.Size.S)
    core.edit_estimate(project_engine, tree["A"], models.Size.XL)
    core.undo(project_engine)
    assert core.get_branch(project_engine, tree["A"]).estimate is models.Size.S
    core.undo(project_engine)
    assert core.get_branch(project_engine, tree["A"]).estimate is None

def test_edit_estimate_pruned_raises(...)  # prune A, expect BranchPrunedError, estimate unchanged
def test_edit_estimate_missing_raises(...)  # id 99 → BranchNotFoundError

# test_db.py, next to test_upgrade_adds_empty_details: downgrade to "0008", insert a branch
# and a change row, reopen; assert SELECT estimate → (None,) and the change row is still there.
def test_upgrade_adds_no_estimate_and_keeps_history(tmp_path) -> None: ...
```

Use the fixture names `test_core.py` already uses for the standard tree; adapt the fixture spelling, not the assertions. Update existing exact `BranchDetails(...)`/`BranchRef(...)` equality asserts only if they fail (the default keeps most passing).

- [ ] **Step 2: Run, expect FAIL** — `uv run pytest tests/test_models.py tests/test_core.py tests/test_db.py -k "estimate or size" -n0` → `AttributeError`/`ImportError` on `Size`/`edit_estimate`.
- [ ] **Step 3: Implement** the Produces list; generate and clean the migration (upgrade: `add_column(sa.Column("estimate", sa.Enum(..., native_enum=False, length=2), nullable=True))` in `batch_alter_table`; comment that no rows change so history stays; downgrade drops it).
- [ ] **Step 4: Run, expect PASS** — same command, then full `uv run pytest`.
- [ ] **Step 5: Commit** — `feat: branch estimate in model and core`

### Task 2: CLI

**Files:**
- Modify: `src/saikei/cli.py` (`edit estimate`, `_format_table`, `_format_branch`, `edit` group docstring)
- Test: `tests/test_cli.py`

**Interfaces:**
- Consumes: `core.edit_estimate`, `models.Size`, `estimate` on `BranchView`/`BranchDetails`.
- Produces:
  - `bonsai edit estimate ID SIZE`, `SIZE` = `click.Choice(["XS","S","M","L","XL","-"], case_sensitive=False)`; `-` clears. Errors as `edit goal`.
  - `list` columns: `RANK  ID  STATUS  EST  TITLE  PARENT`; EST left-aligned, `size.label` or `-`.
  - `show`: line `Estimate: M (~1 day)` / `Estimate: -` directly after `Status:`.

- [ ] **Step 1: Write failing tests**

```python
def test_edit_estimate_sets(project) -> None:  # ["edit","estimate","1","m"] → exit 0; show contains "Estimate: M (~1 day)"
def test_edit_estimate_clears(project) -> None:  # set S, then "-" → show contains "Estimate: -"
def test_edit_estimate_rejects_unknown_size(project) -> None:  # "XXL" → exit_code 2, estimate still None
def test_edit_estimate_missing_branch(project) -> None:  # id 99 → exit 1, message names the branch
def test_list_shows_estimate_column(project) -> None:
    # set estimate S on 1; header line split() == ["RANK","ID","STATUS","EST","TITLE","PARENT"]; row has "S"; unset rows show "-"
```

Update existing `list`/`show` exact-output tests for the new column/line.
- [ ] **Step 2: Run, expect FAIL** — `uv run pytest tests/test_cli.py -k estimate -n0` → `No such command 'estimate'`.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run, expect PASS** — full `uv run pytest tests/test_cli.py`.
- [ ] **Step 5: Commit** — `feat: bonsai edit estimate, estimate in list and show`

### Task 3: Pie on labels

**Files:**
- Modify: `src/saikei/templates/_label.html`, `src/saikei/layout.py`, `src/saikei/static/page.css`
- Test: `tests/test_layout.py`, `tests/test_browser.py`, `tests/__snapshots__/test_web.ambr` (regenerate)

**Interfaces:**
- Consumes: `estimate` on `PlacedBranch` and `BranchRef` (the label macro takes either).
- Produces:
  - Label: `<span class="square n-…"></span><span class="estimate" role="img" aria-label="Estimate: M ~1 day" title="M · ~1 day">◑</span>{{ title }} <span class="id">#id</span>`; unset: content `–`, `aria-label="Not estimated"`, `title="Not estimated"`.
  - CSS: `.estimate { display: inline-block; width: 1.2em; text-align: center; }` (tree labels are 10px → 12px slot); unset gets `color: var(--muted)`.
  - `layout.ESTIMATE_SLOT = 12` (px), added to the label width in both `label_columns` and `label_end`, so the grid and tree width account for it.

- [ ] **Step 1: Write failing tests**

```python
# test_layout.py
def test_label_width_counts_estimate_slot() -> None:
    assert layout.label_columns("") == math.ceil((14 + layout.ESTIMATE_SLOT) / layout.COL)
    tree = layout.layout_tree([layout.Node(1, None, "Root", models.Status.TODO, 0)])
    b = tree.branches[0]
    assert tree.width == b.x + layout.ROOT_NODE / 2 + 5 + layout.ESTIMATE_SLOT + len(b.label) * layout.CHAR_WIDTH + layout.PAD

# test_browser.py
def test_estimate_slot_same_width_set_or_not(page, live_url, database) -> None:
    # edit_estimate(engine, 4, Size.XL) via core; goto; widths of
    # 'a.branch[data-branch-id="4"] .estimate' (●) and '[data-branch-id="3"] .estimate' (–) equal;
    # their text is "●" and "–"; x of the title text start equal relative to the square.
```

- [ ] **Step 2: Run, expect FAIL** — `uv run pytest tests/test_layout.py tests/test_browser.py -k estimate -n0`.
- [ ] **Step 3: Implement.** Fix existing layout tests whose hard-coded widths/columns shift by the slot (recompute, don't loosen).
- [ ] **Step 4: Run, expect PASS**, then `uv run pytest --snapshot-update tests/test_web.py`, check the snapshot diff only adds the estimate span, then full `uv run pytest`. Take a scratch screenshot (AGENTS.md "Looking at the UI") of a tree with mixed estimates and check alignment and that no edge runs over a label.
- [ ] **Step 5: Commit** — `feat: estimate pie on branch labels`

### Task 4: Estimate menu in the panel

**Files:**
- Modify: `src/saikei/templates/branch.html`, `src/saikei/web.py`, `src/saikei/static/page.js`, `src/saikei/static/page.css`
- Test: `tests/test_web.py`, `tests/test_browser.py`

**Interfaces:**
- Consumes: `core.edit_estimate`, `models.Size`, `BranchDetails.estimate`.
- Produces:
  - Header: `[status-trigger][estimate-trigger] title #id ×`. `<button type="button" class="estimate-trigger" popovertarget="estimate-menu" aria-haspopup="menu" aria-label="Estimate: M">◑</button>` (`–`, `"Estimate: none"` when unset).
  - `<div id="estimate-menu" class="status-menu" popover role="menu" aria-label="Estimate">` with six `menuitemradio` buttons, in order `○ XS ≪1h`, `◔ S ~1h`, `◑ M ~1 day`, `◕ L ~1 week`, `● XL ≫1 week`, `– none`; `aria-checked` on the current; each `hx-post="/branches/ID/estimate" hx-vals='{"estimate": "<value or empty>"}' hx-target="#panel"`.
  - `POST /branches/<id>/estimate`, form field `estimate` = `xs|s|m|l|xl` or `""` (clear). Uses `require_shown_branch_and_field`; invalid value → `status_line_error("invalid estimate")`; `BranchNotFoundError`/`BranchPrunedError` → `status_line_error`; success → `branch.html` with `message="Saved"`.
  - page.js: the status-menu code works for any `[popover][role=menu]` in the panel, anchored under its `[popovertarget=<menu id>]` trigger. Escape guard checks `[popover]:popover-open`. The mousedown `pressed` selector covers `.estimate-trigger` and both menus' buttons. Trigger CSS shares `.status-trigger`'s rules (selector list), the pie sized to the title font.

- [ ] **Step 1: Write failing tests**

```python
# test_web.py
def test_set_estimate(...)  # POST /branches/2/estimate {"estimate": "l"} → 200, get_branch(2).estimate is Size.L, body has 'aria-label="Estimate: L"'
def test_clear_estimate(...)  # set M, POST "" → estimate None
def test_invalid_estimate(...)  # "huge" → 422, HX-Retarget "#save-status", estimate unchanged
def test_estimate_hidden_branch_404(...)  # pruned branch → 404
def test_estimate_menu_marks_current(...)  # GET panel with M: exactly one aria-checked="true" inside #estimate-menu, on the "M" item

# test_browser.py — copy of test_status_menu_click_survives_catch_up_reload for the estimate menu:
def test_estimate_menu_click_survives_catch_up_reload(page, live_url, database) -> None:
    # open #4, focus goal field, external edit_title, wait; click .estimate-trigger;
    # expect #estimate-menu visible and focus on the checked item ("– none");
    # ArrowUp focuses "● XL"; click menuitemradio "◑ M ~1 day";
    # expect 'a.branch[data-branch-id="4"] .estimate' to have text "◑".
```

- [ ] **Step 2: Run, expect FAIL** — `uv run pytest tests/test_web.py tests/test_browser.py -k estimate -n0`.
- [ ] **Step 3: Implement.** Status browser test must still pass unchanged.
- [ ] **Step 4: Run, expect PASS**, full `uv run pytest` (update the panel snapshot), scratch screenshot of the open menu.
- [ ] **Step 5: Commit** — `feat: estimate menu in the branch panel`

### Task 5: Skills

**Files:**
- Modify: `src/saikei/claude_plugin/skills/using-bonsai/SKILL.md`, `split/SKILL.md`, `capture/SKILL.md`, `next-task/SKILL.md`

**Interfaces:** consumes the CLI from Task 2.

- [ ] **Step 1: Edit**
  - `using-bonsai`: Concepts gains **Estimate** — the size table from Global Constraints; size as one engineer doing all of it (code, tests, migration, UI, docs, review), not as the AI's own time; pick the closer size when between two; XL means split first. Commands block gains `bonsai edit estimate ID XS|S|M|L|XL|-`. Free list gains `bonsai edit estimate`.
  - `split`: drafts carry an estimate; XL is too big to start (split it); after creating each sub-branch run `bonsai edit estimate NEW_ID SIZE`.
  - `capture`: proposal includes an estimate; set it after `bonsai branch`.
  - `next-task`: after `bonsai show ID`, if `Estimate: -`, estimate it with `bonsai edit estimate`; an XL goes to `bonsai:split`.
- [ ] **Step 2: Verify** — `uv run pytest tests/test_plugin.py` passes; every command named in the skills exists (`bonsai edit estimate --help` runs).
- [ ] **Step 3: Commit** — `docs: estimating in the bonsai skills`
