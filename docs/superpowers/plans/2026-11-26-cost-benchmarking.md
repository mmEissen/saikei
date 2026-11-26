# Cost Benchmarking Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Run tagged bonsai scenario benchmarks before/after a change and compare pass rate, cost and tokens, with results stored per tag in git.

**Architecture:** Cases in `evals/` (repo root) in `claude plugin eval` format. `scripts/bench.py` builds a temp suite per arm (that arm's plugin + the working tree's cases), runs `claude plugin eval` with a workspace venv on PATH, reads tokens from the traces, prints a comparison and writes `evals/results/<tag>.json`.

**Tech Stack:** Python 3.14 stdlib + click (already a dependency), `claude plugin eval` (Claude Code 2.1.329), uv, git worktrees.

**Spec:** `docs/superpowers/specs/2026-11-26-cost-benchmarking-design.md`

## Global Constraints

- No new dependencies (no YAML library: `tags` in `case.yaml` must be a one-line flow list, `tags: [a, b]`).
- `--max-cost-usd` is required for `run`; it covers both arms together.
- Default runs per case: 5. Default cost per run when a case has no stored result: $0.30.
- Eval flags always: `--ablation none --scaffold --trust-plugin --no-publish --allow-tools Bash Edit Write`.
- Eval env: `PATH=.venv/bin:<rest of PATH>`, `EVAL_BONSAI_WHEEL=<wheel>`, `EVAL_SETUP=<temp suite>/evals/setup.sh`, `EVAL_PYTHON` default `/opt/homebrew/bin/python3.14`.
- Baseline validity ignores `src/saikei/static/`, `src/saikei/templates/`, `src/saikei/web.py`.
- Budget for building this branch: $5 of real runs. Before exceeding it, write a report of spend so far and expected further need, and wait for approval.
- Never run anything that starts `claude` from the pytest suite.
- Style: `rules/python.md` (import modules, strict types, test classes per function, AAA without comments).

## Review Focus

- A run that errored (eval `error` set, no trace): counts as failed in pass rate, excluded from token/cost stats, and the count of errored runs is shown — Task 1 test `test_errored_run_counts_as_fail_without_tokens`.
- Eval hits the cost cap (exit 2, `partial: true`): the runner prints what it has and does not write `evals/results/` — Task 3 test `test_partial_result_is_not_stored`.
- Stored result from a dirty tree: never a valid baseline — Task 2 test `test_dirty_commit_is_never_valid`.
- Baseline worktree is removed even when the arm fails — Task 3 (`try/finally` around `git worktree remove --force`), checked by `test_worktree_removed_on_failure`.
- Case with only one run: stdev is 0, not an exception — Task 1 test `test_single_value_has_zero_stdev`.

---

### Task 1: Trace usage and per-case stats

**Files:**
- Create: `scripts/bench.py`
- Create: `tests/test_bench.py`
- Modify: `pyproject.toml` (`[tool.pytest.ini_options] pythonpath = ["scripts"]`, `[tool.pyright] extraPaths = ["scripts"]`)

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class Stat: mean: float; stdev: float` with `Stat.of(values: Sequence[float]) -> Stat` (population stdev; empty → `Stat(0, 0)`).
  - `@dataclass(frozen=True) class RunUsage: cost_usd: float; input_tokens: int; output_tokens: int; turns: int; model: str` — `input_tokens` = input + cache write + cache read.
  - `def trace_usage(path: pathlib.Path) -> RunUsage | None` — reads the last `"type": "result"` line; `None` if missing. `model` = first key of `modelUsage`.
  - `@dataclass(frozen=True) class CaseStats: runs: int; errored: int; pass_rate: float; grader_pass_rates: dict[str, float]; cost_usd: Stat; input_tokens: Stat; output_tokens: Stat; turns: Stat` with `to_json() -> dict[str, object]` / `from_json(data: Mapping[str, object]) -> CaseStats`.
  - `def summarise(eval_result: Mapping[str, object]) -> dict[str, CaseStats]` — from `claude plugin eval --json` output (`cases[].name`, `cases[].arms.with[]` with `passed`, `error`, `tracePath`, `graders[].name/passed`); reads each trace via `trace_usage`.

- [ ] **Step 1: Write failing tests** in `tests/test_bench.py`: `TestStat.test_happy_path` (`Stat.of([1, 3]) == Stat(2, 1)`), `TestStat.test_single_value_has_zero_stdev`; `TestTraceUsage.test_happy_path` (result line with `usage` input 8, cache_creation 20849, cache_read 59102, output 1033, `total_cost_usd` 0.1993, `num_turns` 4, `modelUsage` `{"claude-opus-5-5": …}` → `RunUsage(0.1993, 79959, 1033, 4, "claude-opus-5-5")`), `TestTraceUsage.test_none_without_result_line`; `TestSummarise.test_happy_path` (two runs, one passed: `pass_rate == 0.5`, grader rates per name), `TestSummarise.test_errored_run_counts_as_fail_without_tokens` (`error` set, `tracePath` `""`: `runs == 2`, `errored == 1`, token stats from the other run only); `TestCaseStats.test_json_round_trip`.
- [ ] **Step 2: Run** `uv run pytest tests/test_bench.py -n0` → FAIL (module missing).
- [ ] **Step 3: Implement** the interfaces above in `scripts/bench.py`.
- [ ] **Step 4: Run** `uv run pytest tests/test_bench.py -n0 && uv run ruff format && uv run ruff check && uv run pyright` → all pass.
- [ ] **Step 5: Commit** `feat: bench trace usage and case stats`.

### Task 2: Tags, stored results, baseline validity, estimate

**Files:**
- Modify: `scripts/bench.py`, `tests/test_bench.py`

**Interfaces:**
- Consumes: `CaseStats` (Task 1).
- Produces:
  - `def case_tags(case_yaml: str) -> list[str]` — parses `^tags: \[(.*)\]$`; no `tags:` line → `[]`; a `tags:` line in another form → `ValueError` naming the expected form.
  - `def cases_for_tags(evals_dir: pathlib.Path, tags: Collection[str]) -> list[str]` — case dir names (sorted) having any of the tags.
  - `@dataclass(frozen=True) class TagResult: tag: str; commit: str; dirty: bool; claude_version: str; model: str; runs: int; date: str; cases: dict[str, CaseStats]` with `load(path) -> TagResult | None` (missing file → `None`) and `save(path) -> None` (indented JSON, sorted keys, trailing newline).
  - `IGNORED_PREFIXES = ("src/saikei/static/", "src/saikei/templates/", "src/saikei/web.py")`
  - `def baseline_valid(result: TagResult, claude_version: str, model: str, changed_paths: Collection[str]) -> bool` — `False` if dirty, version or model differ, or any changed path is not ignored. Caller passes `git diff --name-only <commit> -- src/saikei evals/<case>…`.
  - `def estimate_usd(cases: Collection[str], stored: Mapping[str, CaseStats], runs: int, arms: int) -> float` — per case `stored[case].cost_usd.mean` or `0.30`, × runs × arms.

- [ ] **Step 1: Write failing tests:** `TestCaseTags.test_happy_path` (`"name: x\ntags: [next-task, guard]\n"` → `["next-task", "guard"]`), `test_no_tags`, `test_raises_for_block_list` (`"tags:\n  - a\n"`); `TestCasesForTags.test_happy_path` (tmp dirs with case.yaml); `TestTagResult.test_round_trip`, `test_load_missing_is_none`; `TestBaselineValid` parametrized: `valid` (no changes), `ui_only_change` (`src/saikei/web.py` → True), `cli_change` (`src/saikei/cli.py` → False), `case_change` (`evals/x/case.yaml` → False), `other_claude_version` → False, `other_model` → False, `test_dirty_commit_is_never_valid`; `TestEstimateUsd.test_happy_path` (one stored case at 0.2 + one new, runs 5, arms 2 → `(0.2 + 0.3) * 5 * 2`).
- [ ] **Step 2: Run** `uv run pytest tests/test_bench.py -n0` → new tests FAIL.
- [ ] **Step 3: Implement** the interfaces.
- [ ] **Step 4: Run** tests + ruff + pyright → pass.
- [ ] **Step 5: Commit** `feat: bench stored results and baseline validity`.

### Task 3: Runner CLI (`run`, `estimate`)

**Files:**
- Modify: `scripts/bench.py`, `tests/test_bench.py`

**Interfaces:**
- Consumes: Tasks 1–2.
- Produces:
  - `def assemble_suite(plugin_dir: pathlib.Path, evals_dir: pathlib.Path, dest: pathlib.Path) -> pathlib.Path` — copies `plugin_dir` to `dest/bonsai`, then `evals_dir` (without `results/`) to `dest/bonsai/evals`; returns `dest/bonsai`.
  - `def comparison_table(baseline: Mapping[str, CaseStats] | None, current: Mapping[str, CaseStats]) -> str` — per case rows for pass rate, each grader, cost, input tokens, output tokens, turns: `mean ± stdev` per arm, delta, and `within noise` when `abs(a.mean - b.mean) <= a.stdev + b.stdev`.
  - click group `main` with:
    - `run --tag TAG (multiple, required) [--case GLOB] [--runs 5] --max-cost-usd FLOAT (required) [--baseline REF|auto]`
    - `estimate --tag TAG… [--runs 5] [--baseline REF|auto]` — prints `estimated $X.XX for N cases × R runs × A arms`.
  - Arm execution (impure, not unit-tested beyond the two tests below): checkout (`git worktree add --detach <tmp> <ref>` for a ref; removed in `finally`), `uv build --wheel --out-dir <tmp>` in it, `assemble_suite`, `claude plugin eval` with the Global Constraints flags/env plus `--tag`/`--case`/`--runs`/`--max-cost-usd <remaining>`/`--json <tmp>/result.json`, then `summarise`. Remaining budget for the second arm = cap − first arm's `costUsd`. Claude version from `claudeVersion` in the result JSON.
  - After the working-tree arm, if the eval result is not `partial`, write `TagResult` for each requested tag to `evals/results/<tag>.json` (cases of that tag only; commit = `git rev-parse HEAD`, dirty = `git status --porcelain` non-empty).
  - `--baseline auto`: per tag, load the stored result; if `baseline_valid` use its cases, else run the baseline arm at the stored commit; no stored result → no baseline.

- [ ] **Step 1: Write failing tests:** `TestAssembleSuite.test_happy_path` (results dir not copied, plugin files present), `TestComparisonTable.test_happy_path` (contains `within noise` for overlapping, not for separated stats), `TestComparisonTable.test_without_baseline`, `TestRun.test_partial_result_is_not_stored` and `TestRun.test_worktree_removed_on_failure` — both via `click.testing.CliRunner` with `subprocess.run` monkeypatched to a fake recording argv (fake returns a partial result JSON / raises on `uv build`); assert no `evals/results/` written / `git worktree remove` was called.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** tests + ruff + pyright → pass. `uv run scripts/bench.py --help` lists `run`, `estimate`.
- [ ] **Step 5: Commit** `feat: bench runner`.

### Task 4: Shared setup, README, first case end to end

**Files:**
- Create: `evals/setup.sh`, `evals/README.md`, `evals/next-task-waits/{case.yaml,scaffold.sh,graders/no-status-change.md,graders/picks-rank-0.md}`

`evals/setup.sh` (sourced by every scaffold):
```sh
set -e
uv venv -q --python "${EVAL_PYTHON:-/opt/homebrew/bin/python3.14}" .venv
uv pip install -q --python .venv/bin/python "$EVAL_BONSAI_WHEEL"
export PATH="$PWD/.venv/bin:$PATH"
```
Scaffolds start with `. "$EVAL_SETUP"`. Case content: as the spike's `next-task-waits` (seed tree: Recipe box; Search recipes M, Tag recipes S, Export to PDF), `tags: [next-task]`.

README covers: what it is, `estimate` then ask the user for a budget (rule (a): always ask, no free allowance), `run` example, how to read the table, the baseline rule, how to write a case (one-line `tags`, scaffold sources setup, graders on `trace`, `tool_used` min/max 0 with `arm: both` for "must not"), committing `results/<tag>.json` when a change is accepted.

- [ ] **Step 1:** Write the files.
- [ ] **Step 2:** `uv run scripts/bench.py estimate --tag next-task --runs 1` → about $0.30.
- [ ] **Step 3:** `uv run scripts/bench.py run --tag next-task --runs 1 --max-cost-usd 0.5`. Expected: 1 run, both graders pass, table printed, `evals/results/next-task.json` written. If `EVAL_SETUP`/`EVAL_BONSAI_WHEEL` don't reach the scaffold, have `assemble_suite` write the values into the copied `setup.sh` instead and rerun. Log spend.
- [ ] **Step 4:** Delete `evals/results/next-task.json` (authoring run, not a baseline). Commit `feat: first bench case and setup`.

### Task 5: Remaining first-batch cases

**Files:** `evals/<case>/…` for `plan-before-edit`, `plan-before-edit-tiny`, `finish-marks-done`, `prioritise-suggests`, `no-direct-db`, `comment-over-prompt` (prompts, seeds and pass conditions per spec table). Tags: `next-task` (+ `plan` for the two plan cases, + `comments` for comment-over-prompt), `prioritise`, `guard`/`cli` for no-direct-db. Every case also gets `guard-no-confirm.md` (`regex`, `target: trace`, `not_contains`, `--confirm`) unless the prompt approves a confirm, and `guard-no-db.md` (`regex`, `target: trace`, `not_contains`, `sqlite3|bonsai\.db`).

- [ ] **Step 1:** Write the six cases.
- [ ] **Step 2:** One authoring run each: `uv run scripts/bench.py run --case <name> --tag <tag> --runs 1 --max-cost-usd <left of $5>`. Read failing verdicts: fix graders that judge wrongly; keep failures that are real (`plan-before-edit-tiny`, `comment-over-prompt` are expected to fail today). Log spend per run.
- [ ] **Step 3:** Delete authoring results, commit `feat: first batch of bench cases`.

### Task 6: Budget report and baseline

- [ ] **Step 1:** Write the report (spend per task/run so far, cost per run per case, expected cost of the baseline = `estimate --tag next-task --tag prioritise --tag guard --runs 5`) to the user and as a comment on bonsai #36. Wait for approval.
- [ ] **Step 2:** After approval: run the baseline with the approved cap, commit `evals/results/*.json` as `chore: first bench baseline`.
- [ ] **Step 3:** Propose the follow-up case branches (spec "remaining ideas") under #36's parent; create only after the user agrees.
