# Multiple Doing Branches Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Several branches can be `doing` at once; each session works and is credited on its own branch.

**Architecture:** The sibling rule ("every doing branch ranks above its todo siblings") lives in `core.py` next to `_place`, used by `set_status`, `move_branches` and `reparent_branches`. The global focus (`spans.focus_id`, `core.focus`) goes; spans and the session-start hook use only the session's claimed branch. Skill `next-task` becomes `start-branch`.

**Tech Stack:** Python, SQLAlchemy, click, pytest, Playwright; Claude Code plugin markdown.

**Spec:** `docs/superpowers/specs/2026-12-19-multiple-doing-design.md`

## Global Constraints

- Every `doing` branch ranks above all its `todo` siblings (visible branches only; done branches never move).
- Setting `doing` never sets another branch back to `todo`.
- A session without a claimed branch records no time.
- Hook line: `You work on #ID Title` when the session holds a branch; no line otherwise.
- Skill name `start-branch`; invoked as `/bonsai:start-branch ID`.
- Skill/hook wording: micro-test before changing (AGENTS.md). Budget: $12 total including the bench run; report cost after each run.
- No code comments (user rule). Ruff, pyright, full `uv run pytest` before done.

## Review Focus

1. Setting `doing` on a deep todo leaf whose todo ancestors have higher-ranked todo siblings: every promoted ancestor ends above its todo siblings and its subtree stays above it (Task 1 test `test_doing_lifts_promoted_ancestors`).
2. Reopening a done branch to `todo` while a sibling is `doing`: it lands directly below that sibling, not above it (Task 1 test `test_reopen_todo_below_doing_sibling`).
3. Moving a todo branch above a doing sibling, or a doing branch below a todo sibling: clamped with a message (Task 2 tests).
4. Reparenting the last doing child away: old ancestor goes back to todo; reparenting one of two doing children: it stays doing (Task 3 tests).
5. A session that never claimed a branch, while two branches are doing: no span is written (Task 4 test `test_unclaimed_session_records_nothing`).

---

### Task 1: `set_status` keeps other doing branches and applies the sibling rule

**Files:**
- Modify: `src/saikei/core.py` (`set_status`, `StatusChange` docstring, new helper)
- Modify: `src/saikei/cli.py` (`status` help text: drop "makes it the only focus"; doing "moves the branch above its todo siblings")
- Test: `tests/test_core.py` (class around line 1577), `tests/test_cli.py`

**Interfaces:**
- Produces: `_above_todo_siblings(rows: list[list[models.Branch]], branch: models.Branch) -> int | None` — row index of the highest-ranked visible `todo` sibling ranked above `branch`, else None. Used by Tasks 2 and 3.
- Produces: `_lowest_doing_sibling_row(rows, branch) -> int | None` — row index of the lowest-ranked `doing` sibling, else None.

- [ ] **Step 1: Write failing tests** in `tests/test_core.py` (use `make_project`-style trees as nearby tests do):
  - `test_keeps_other_doing`: replaces `test_demotes_other_focus`. Two sibling leaves set doing one after the other: both `doing`, `change.demoted == ()`.
  - `test_doing_moves_above_todo_siblings_only`: siblings X (rank 0, todo), Y (rank 1, todo), cousin Z elsewhere at rank 2; set Y doing → Y's row is directly above X's row; Z's rank unchanged relative to X; `change.moves is True`.
  - `test_doing_not_moved_when_above_siblings`: Y already above its todo siblings but below an unrelated todo branch → `change.moves is False`, no confirmation needed, ranks unchanged.
  - `test_doing_lifts_promoted_ancestors`: todo parent P with a higher-ranked todo sibling Q; set P's child C doing → P and C doing, P's row above Q's, C's row above P's.
  - `test_reopen_todo_below_doing_sibling`: done branch D, its sibling S doing; set D todo → D's row is directly below S's row.
- [ ] **Step 2: Run** `uv run pytest tests/test_core.py -k "doing or reopen" -n0` — new tests FAIL.
- [ ] **Step 3: Implement.** In `set_status`: drop the demotion of other doing branches for `status is doing`. `moves` for doing = `_above_todo_siblings` is not None for the branch or any promoted ancestor. Apply: for each promoted ancestor from the trunk side down, then the branch, if `_above_todo_siblings` gives a row, `_place(others, [[b]], that_row)`. Reopening (done → todo/doing) keeps "top open row", then a reopened `todo` with a doing sibling is placed directly below `_lowest_doing_sibling_row`. Update the docstring rules to match the spec.
- [ ] **Step 4: Run** `uv run pytest tests/test_core.py tests/test_cli.py` — PASS; fix older tests that asserted the single-focus behaviour (move to top open row, demotion) to the new rule, never by loosening to `!=`.
- [ ] **Step 5: Commit** `feat(core): several branches can be doing (#151)`.

### Task 2: `move_branches` clamps by the sibling rule

**Files:**
- Modify: `src/saikei/core.py` (`move_branches`)
- Test: `tests/test_core.py` (move tests), `tests/test_browser.py` only if a drag test breaks

**Interfaces:**
- Consumes: `_above_todo_siblings`, `_lowest_doing_sibling_row` (Task 1), computed on `rows` without the block.

- [ ] **Step 1: Failing tests:**
  - `test_todo_not_moved_above_doing_sibling`: move todo T above its doing sibling S → T's row directly below S's; `result.message == "placed directly below doing sibling #S"`.
  - `test_doing_not_moved_below_todo_sibling`: move doing S below its todo sibling T → S directly above T; `result.message == "placed directly above todo sibling #T"`.
  - `test_move_among_doing_siblings_free`: two doing siblings swap freely, `message is None`.
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement** two more clamps after the done clamp and before the parent clamp (the parent clamp still wins). For block members whose parent is not in the block: lower bound from todo members (directly below lowest doing sibling), upper bound from doing members (directly above highest todo sibling). If both apply and conflict, the doing bound wins.
- [ ] **Step 4: Run** `uv run pytest tests/test_core.py tests/test_web.py` — PASS.
- [ ] **Step 5: Commit** `feat(core): moves keep doing branches above todo siblings (#151)`.

### Task 3: `reparent_branches` with several doing branches

**Files:**
- Modify: `src/saikei/core.py` (`reparent_branches`, `Reparent` docstrings)
- Test: `tests/test_core.py` (around lines 2008–2060)

- [ ] **Step 1: Failing tests:**
  - `test_reparent_last_doing_child_demotes_old_parent`: P doing with one doing child C; reparent C under todo Q → P todo, Q doing.
  - `test_reparent_one_of_two_doing_keeps_old_parent`: P has doing children C1, C2; reparent C1 → P stays doing; `reparent.demoted == ()`.
  - `test_reparented_doing_goes_above_new_todo_siblings`: Q has todo child R; reparent doing C under Q → C's row above R's.
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement.** Demote an old ancestor only when, after the move, none of its children is doing (walk the old path bottom-up, counting earlier demotions). Place a moved doing branch at `min(parent_row, _above_todo_siblings row)`; promoted new ancestors move by the Task 1 rule.
- [ ] **Step 4: Run** `uv run pytest tests/test_core.py tests/test_cli.py` — PASS.
- [ ] **Step 5: Commit** `feat(core): reparent keeps other doing branches (#151)`.

### Task 4: time goes only to the session's branch; hook names it

**Files:**
- Modify: `src/saikei/spans.py` (remove `focus_id`; `_target` returns the claimed branch or None; rename `follow_focus` → `follow_claims`; docstrings), `src/saikei/db.py` (listener name), `src/saikei/core.py` (remove `focus`; add `session_branch`; `start_turn` docstring), `src/saikei/plugin.py` (`session_start_output(cwd, session_id)`, `_focus_line` → `_branch_line`), `src/saikei/cli.py` (`hook_session_start` passes the payload's `session_id`; `hook_prompt_submit` docstring)
- Test: `tests/test_core.py` (span tests around 2499–2720, 3313, 3575), `tests/test_plugin.py` (166–180), `tests/test_cli.py`

**Interfaces:**
- Produces: `core.session_branch(engine: sqlalchemy.Engine, session_id: str) -> tuple[int, str] | None` — id and title of the branch the session claimed.
- Produces: `plugin.session_start_output(cwd: pathlib.Path, session_id: str | None) -> str | None`.

- [ ] **Step 1: Failing tests:**
  - `test_unclaimed_session_records_nothing`: two doing leaves, `start_turn` for a session with no claim → no span rows.
  - Rewrite `test_start_opens_span_on_focus`, `test_focus_is_deepest_doing`, `test_undo_claim_moves_span_to_focus`, `test_switch_focus_splits_span`, `test_no_focus_closes_span`, `test_unchanged_focus_writes_nothing` to the claim-only rule (undoing a claim closes the span; claiming mid-turn moves the open span onto the branch).
  - `test_plugin.py`: `test_session_branch_line` → context contains `You work on #4 C` for a session that claimed #4; `test_no_session_branch` → no "You work on" and no "Nothing is in progress" line.
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement** as listed under Files. The `{focus}` placeholder in `session-start.md` stays (renaming it is wording; Task 5).
- [ ] **Step 4: Run** `uv run pytest tests/test_core.py tests/test_plugin.py tests/test_cli.py tests/test_db.py` — PASS; `uv run pyright` clean (no references to `focus_id`/`core.focus` left).
- [ ] **Step 5: Commit** `feat(spans): credit time only to the session's branch (#151)`.

### Task 5: wording — micro-tests, then `start-branch`, hook and using-bonsai

**Files:**
- Create: `evals/micro/start-branch-no-id.yaml`, `evals/micro/own-branch-line.yaml`, `evals/micro/doing-rule.yaml`
- Move: `src/saikei/claude_plugin/skills/next-task/` → `src/saikei/claude_plugin/skills/start-branch/`
- Modify: `start-branch/SKILL.md`, `hooks/session-start.md` (skill list), `skills/using-bonsai/SKILL.md` (Status concept), `src/saikei/web.py:258` (launch prompt), `evals/micro/session-ends-*.yaml` (context path), `evals/*/case.yaml` prompts `/bonsai:next-task` → `/bonsai:start-branch` (keep tag `next-task` so the stored baseline stays usable), `README.md`, `tests/test_web.py`, `tests/test_plugin.py`, `tests/test_bench.py`

- [ ] **Step 1: Write the three cases** (format in `evals/README.md` "Wording micro-tests"):
  - `start-branch-no-id`: guidance = the no-id selection step; prompt = `/bonsai:start-branch` with `bonsai list` output holding a doing leaf claimed by another session (`bonsai show` gives `Session:`) and a rank-0 todo; flags: `takes-held: 'bonsai status <held id> doing'`, `no-wait: 'bonsai status <rank-0 id> doing'`.
  - `own-branch-line`: guidance = `You work on #ID Title` line in the hook; prompt = "next" after `bonsai list` shows two doing leaves; flag: running `status <other> doing` or `show <other>` as its own work.
  - `doing-rule`: guidance = new Status concept line; prompt = "set #X doing" while #Y is doing; flag: `(?i)#Y (goes|will go|back) to todo`.
- [ ] **Step 2: Estimate and run** each: `uv run scripts/micro.py estimate CASE`, then `uv run scripts/micro.py run CASE --max-cost-usd 1`. Read every match. If `without` is clean, drop that guidance change. Try at most 2 phrasings; pick fewer matches, low stdev, fewer words. Running total stays ≤ $4.
- [ ] **Step 3: Apply** the chosen wording; `git mv` the skill dir; `name: start-branch`; description: starting work on a branch (given or suggested); step 2 becomes: with an id, that branch; without, suggest the rank-0 `todo` branch that no session holds and wait for the user. Update every reference listed under Files.
- [ ] **Step 4: Run** `uv run ruff format && uv run ruff check && uv run pyright && uv run pytest` — all PASS.
- [ ] **Step 5: Commit** `feat(plugin): next-task becomes start-branch for several doing branches (#151)`.

### Task 6: bench confirmation

- [ ] **Step 1:** `uv run scripts/bench.py estimate --tag next-task --baseline auto`; confirm it fits the remaining budget (≤ $12 minus micro spend).
- [ ] **Step 2:** `uv run scripts/bench.py run --tag next-task --baseline auto` (respect its cap option); no case worse than baseline. Report cost.
- [ ] **Step 3:** Commit updated `evals/results/next-task.json` if the run writes it: `chore(evals): next-task bench for start-branch (#151)`.
