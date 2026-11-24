# Use for this project Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Move saikei's own plan from goals.md into a bonsai tree in this repo and make agents here use it.

**Architecture:** No product code. Machine setup via pipx, a throwaway import script (scratchpad, not committed) calling `saikei.core`, and doc changes in the repo.

**Tech Stack:** pipx, Python, `saikei.core`.

**Spec:** `docs/superpowers/specs/2026-11-24-use-for-this-project-design.md`

## Global Constraints
- `.bonsai/` stays gitignored (init writes `.bonsai/.gitignore` = `*`); never commit it.
- Import goes through `core` functions only, no raw SQL.
- No TDD: nothing shipped is code. Proof is `bonsai list --all` compared with goals.md, and a fresh headless session.

## Review Focus
- An item's goal text lost or attached to the wrong branch: compare `bonsai show` for 3 sampled ids against goals.md (Task 2 Step 3).
- Open sibling order inverted: rank order in `bonsai list` must follow file order (Task 2 Step 3).
- Hook still silent here because `bonsai` resolves to something else: `command -v bonsai` points into pipx (Task 1 Step 2).

---

### Task 1: Machine setup

- [ ] **Step 1:** `pipx install --editable /Users/momo/saikei` (if pipx is missing, stop and ask momo).
- [ ] **Step 2:** `command -v bonsai` → a pipx path; `bonsai version` → `0.1.0`.
- [ ] **Step 3:** `bonsai plugin install` → `Installed bonsai plugin...`; `claude plugin marketplace list` shows `saikei` with source `/Users/momo/saikei/src/saikei/claude_plugin`.

### Task 2: Import goals.md

- [ ] **Step 1: Write the scratchpad script** `import_goals.py` (args: goals.md path). Parse: each `- TITLE` line at indent `2*depth`, optional ` - Done` suffix (strip it), the next line `Goal: TEXT` at indent `2*depth+2`. Depth 0 is the trunk.
  - `core.init_project(repo, trunk_title, trunk_goal)`, `engine = core.open_project(repo)`.
  - Create branches in pre-order file order with `core.create_branch` (first created ranks highest, so file order = priority order).
  - Set done in post-order file order with `core.set_status(..., DONE)`; on `ConfirmationNeededError` retry with `confirmed=error.change.token`. Also set "AI skill" done.
  - Set "Use for this project" doing, same retry.
- [ ] **Step 2: Run it** from the repo root with `.venv/bin/python -I <script> goals.md` → no errors; `.bonsai/bonsai.db` exists; `git status` does not list `.bonsai`.
- [ ] **Step 3: Verify:** `bonsai list --all` has as many branches as goals.md has items; done set = `- Done` items + "AI skill"; open branches in file order; "Use for this project", MVP, Saikei are doing. `bonsai show` for "Data framework", "Remove randomised test", "UI Cleanup" matches the goal text.

### Task 3: Repo changes

- [ ] **Step 1:** `git rm goals.md` (its uncommitted edits are captured in the tree now).
- [ ] **Step 2:** AGENTS.md, new section `## Planning` after `## Commands`: "The plan lives in bonsai, not in files: `bonsai list` / `bonsai ui`. Start work with `/bonsai:next-task`."
- [ ] **Step 3:** rules/general.md: replace the `## Issue tracking` section body with "Plan work in bonsai and follow the bonsai skills (`/bonsai:using-bonsai`)."
- [ ] **Step 4: Commit** on branch `chore/use-bonsai`: `chore: plan this project in bonsai` (spec + plan + these changes).

### Task 4: Verify and close

- [ ] **Step 1:** In the repo, `claude -p 'Answer only "yes" or "no": does your context contain a section titled "Using bonsai"?'` → `yes`.
- [ ] **Step 2:** `bonsai status <id of Use for this project> done` → done.
