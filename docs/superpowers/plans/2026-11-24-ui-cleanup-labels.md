# UI Cleanup Labels Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One label style (black title, grey `#id`, done greyed) in tree and panel; status squares in the panel; prune pill in the status row.

**Architecture:** Data types carry what templates need (`BranchRef.status`, `BranchDetails.parent`, `PlacedBranch.title`); templates and CSS render.

**Tech Stack:** Flask + Jinja, SVG, pytest + syrupy.

**Spec:** `docs/superpowers/specs/2026-11-24-ui-cleanup-labels-design.md`

## Global Constraints

- Colours: id `--muted`; done title `--muted`; done id `--faint` (light `#9aa2ad`, dark `#646d78`); prune `#d1435b`.
- Prune copy: `✂ prune`.
- `bonsai show` output unchanged.

## Review Focus

- Done parent/child links: title muted, id faint, in panel and tree.
- Root (no parent) and leaf (no children) render without errors.
- Prune confirm flow still works from the new position.
- Tree label width still fits (no overlap) after the label change.
- Dark mode colours defined for every new token.

---

### Task 1: Data — `BranchRef.status`, `BranchDetails.parent`, `PlacedBranch.title`

**Files:** `src/saikei/core.py`, `src/saikei/layout.py`, `src/saikei/cli.py`, `src/saikei/templates/branch.html` (rename only), `tests/test_core.py`, `tests/test_layout.py`

**Interfaces — Produces:**
- `BranchRef(id: int, title: str, status: models.Status)`
- `BranchDetails.parent: BranchRef | None` (replaces `parent_id`, `parent_title`)
- `PlacedBranch.title: str`; `PlacedBranch.label == f"{title} #{id}"`

- [ ] Update `test_core` get_branch tests to expect `parent=core.BranchRef(id, "A", status)` and children with status; layout test expects `label == "A #2"` and `title == "A"`. Run: FAIL.
- [ ] Implement; template/CLI read `branch.parent.id` / `.title`. Run full suite (snapshots will change in Task 2: update them there).
- [ ] Commit `refactor: branch refs carry status; tree labels drop brackets`.

### Task 2: Rendering

**Files:** `src/saikei/templates/tree.svg`, `branch.html`, `src/saikei/static/page.css`, `tests/test_web.py`, snapshots

- [ ] Tests (`tests/test_web.py`):
  - `TestBranchLabels.test_tree`: tree SVG contains `>A <tspan class="id">#2</tspan></text>`.
  - `TestBranchLabels.test_panel_links`: `/branches/2` children entry has `<span class="square n-todo"></span>C <span class="id">#4</span>`.
  - `TestBranchLabels.test_done`: set 4 done → panel link has class `done`; tree text class `t-done`.
  - `TestPruneButton`: `/branches/2` status group contains `class="prune"` and `✂ prune`; trunk has none.
  Run: FAIL.
- [ ] Tree: `<text …>{{ branch.title }} <tspan class="id">#{{ branch.id }}</tspan></text>`; CSS `.id { fill: var(--muted) }`, `.t-done { fill: var(--muted) }`, `.t-done .id { fill: var(--faint) }`, add `--faint`.
- [ ] Panel: `branch_link(ref)` macro → `<a class="ref{% if done %} done{% endif %}" …><span class="square n-STATUS"></span>TITLE <span class="id">#ID</span></a>`; header `branch-id` → `id` styling, title field muted when done; prune button into `.status-buttons`, `✂ prune`.
- [ ] CSS in `page.css`: `--faint`, `.ref` 10px, square 9px `rx` 2 via `border-radius: 2px`, colours; `.prune` pill red.
- [ ] `--snapshot-update`, full suite, ruff, pyright; review snapshot diffs.
- [ ] Commit `feat: tree-style labels in panel and tree; prune beside status`.
