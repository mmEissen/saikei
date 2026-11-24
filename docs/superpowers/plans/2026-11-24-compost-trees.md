# Compost Trees Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans. Steps use `- [ ]`.

**Goal:** Each compost entry renders as a small tree with edges, like the main tree.
**Architecture:** layout is_root = no parent; core gives each entry's layout nodes; a shared Jinja macro renders trees.
**Tech Stack:** Python, Flask/Jinja, htmx, Playwright.
**Spec:** `docs/superpowers/specs/2026-11-24-compost-trees-design.md`

## Global Constraints
- Compost markup never uses `.branch-tree` or `.branch` classes.
- Main tree HTML unchanged (tree snapshots must pass without update).

## Review Focus
1. Entry root with children in the same rank (ties) still draws edges correctly — covered by layout reuse; snapshot in Task 2.
2. Nested pruned branch inside an entry is left out of that entry's tree — Task 1 test.

### Task 1: layout root + core layout nodes
**Files:** `src/saikei/layout.py`, `src/saikei/core.py`, tests `tests/test_layout.py`, `tests/test_core.py`
- [ ] Tests: `test_root_means_no_parent` (layout of nodes whose top node has a parent id outside the list → `is_root` False, edges still drawn); `TestCompost.test_layout_nodes` (entry B with c1, c2 → nodes with B's parent_id kept, ranks as pruned; nested pruned child left out).
- [ ] Run → FAIL. Implement `is_root=node.parent_id is None`; `CompostNode.rank`; `compost_layout_nodes(entry: CompostNode) -> list[layout.Node]` (parent_id of the entry root = its real parent, children → their parent's id).
- [ ] Run `uv run pytest tests/test_layout.py tests/test_core.py` → PASS. Commit.

### Task 2: render trees in the compost panel
**Files:** `src/saikei/templates/_tree.html` (macro `branch_tree(tree, container_class, branch_class)`), `tree.html`, `compost.html`, `web.py` (`/compost` passes `trees`), `page.css`; tests `tests/test_web.py`, `tests/test_browser.py`
- [ ] Tests: compost panel snapshot updated (trees with `<svg` edges, `compost-tree`, labels `compost-branch`, no `branch-tree`); main tree snapshots unchanged; browser compost tests pass.
- [ ] Implement; tree.html calls the macro with `branch-tree`/`branch` (output identical).
- [ ] Run `uv run pytest tests/test_web.py tests/test_browser.py` → PASS; screenshot check. Commit.
