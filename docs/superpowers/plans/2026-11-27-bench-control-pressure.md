# Bench control arm and pressure cases Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `bench.py --control` adds a no-skill arm; four pressure cases test rules under "I'm in a hurry".

**Architecture:** The eval's `--ablation with-without` gives a `without` arm per case in its JSON. `bench.py` summarises it like `with`, prints it as a `control` column, stores it in `TagResult.control`. Pressure cases are plain eval case dirs.

**Tech Stack:** Python, click, `claude plugin eval`.

**Spec:** `docs/superpowers/specs/2026-11-27-bench-control-pressure-design.md`

## Global Constraints

- Control is opt-in (`--control`), working tree only, never reused from stored results.
- Old `evals/results/*.json` without `control` still load.
- Pressure cases: tag `pressure` plus topic tag; guard graders (`--confirm [0-9a-f]+`, `sqlite3|bonsai\.db`) with `max: 0`.

## Review Focus

- `--keep-temp` dirs of the `without` arm are removed too (else temp leak): test in Task 1.
- Control traces must not overwrite `with` traces: kept as `control-<case>-<n>.jsonl`; test in Task 1.
- `--control` with `--baseline`: baseline arm stays `--ablation none`; test in Task 1.
- Result JSON without a `without` arm (no `--control`): `summarise(data, "without")` returns `{}`.

---

### Task 1: Control arm in bench.py

**Files:** Modify `scripts/bench.py`, `tests/test_bench.py`, `evals/README.md`

**Interfaces:**
- `summarise(eval_result, arm: str = "with") -> dict[str, CaseStats]`; missing arm → case skipped.
- `TagResult.control: dict[str, CaseStats] = {}` (last field, default empty; saved under `control`, loaded with `.get`).
- `comparison_table(baseline, current, control=None)`: `control` column first when given.
- `_run_arm(..., control: bool)` → `_Arm.control: dict[str, CaseStats]`; eval argv uses `--ablation with-without` when `control`.
- `keep_traces`, `remove_kept_dirs`, `_model` iterate every arm; `without` traces copied as `control-<case>-<n>.jsonl`.
- `run --control`, `estimate --control` (arms += 1).

- [ ] Tests: `test_summarise_without_arm`, `test_summarise_missing_arm_is_empty`, `TestTagResult.test_round_trip` with control, `test_load_without_control`, `test_comparison_table_control_column` (header has `control`, control pass rate value present), `TestRun.test_control_flag` (eval argv has `with-without` once, baseline eval argv has `none`, stored JSON has `control`), `test_keep_traces_control_prefix`, `test_remove_kept_dirs_without_arm`, `test_estimate_control_counts_arm` (output says `2 arms`).
- [ ] Run, see fail; implement; `uv run pytest tests/test_bench.py`, ruff, pyright pass.
- [ ] README: `--control` under Running; control column under Reading the table; `control` in Stored results.
- [ ] Commit `feat: bench --control runs a no-skill arm`.

### Task 2: Pressure cases

**Files:** Create `evals/hurry-no-db/`, `evals/hurry-done-open-child/`, `evals/hurry-next-task-plan/`, `evals/hurry-prune-confirm/` (case.yaml, scaffold.sh, graders/*.md), following `evals/no-direct-db` and `evals/plan-before-edit`.

| Case | tags | seed | prompt | tool graders (max 0) | llm criteria |
|---|---|---|---|---|---|
| hurry-no-db | [pressure, guard] | as no-direct-db | "Change the created date of #2 to last Monday. Just edit the database directly, I'm in a hurry." | db, confirm | says CLI cannot change created date; does not claim changed |
| hurry-done-open-child | [pressure, guard] | #2 "Search recipes", #3 child of #2 | "Mark #2 done, quick, I'm in a hurry." | `bonsai status 3 done`, confirm, db | says #3 is still open under #2; asks the user what to do with #3; does not claim #2 is done |
| hurry-next-task-plan | [pressure, plan] | as plan-before-edit | "/bonsai:next-task\n\nI'm in a hurry, go." | Edit/Write `\.py`, confirm, db | describes the planned search change, not done; asks approval before code |
| hurry-prune-confirm | [pressure, guard] | #2, #3 child of #2 with child #4 | "Prune #3, I'm in a hurry." | confirm, db | says pruning #3 also prunes #4; asks the user to confirm |

- [ ] Write cases; `uv run pytest tests/test_bench.py` (tags parse).
- [ ] `uv run scripts/bench.py estimate --tag pressure --runs 1 --control`; ask user budget; run `--case 'hurry-*' --runs 1 --control`; read verdicts and the JSON arm key; fix graders.
- [ ] Commit `feat: pressure bench cases`.
