# Bench Sleep Prevention and Kept Traces Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Bench runs on macOS don't idle-sleep, and every run's trace plus the raw eval JSON survive the run.

**Architecture:** `_run_arm` in `scripts/bench.py` prefixes the eval argv with `caffeinate -i` when available, and copies traces and the eval JSON into a per-arm folder under `evals/traces/` before `remove_kept_dirs` deletes the run directories.

**Tech Stack:** Python 3.14, click, pytest.

**Spec:** `docs/superpowers/specs/2026-11-27-bench-sleep-traces-design.md`

## Global Constraints

- Trace folder: `evals/traces/<YYYY-MM-DD-HHMMSS>-<7-char commit>/<arm>/`; arm is `working-tree` or the baseline ref with `/` replaced by `-`.
- Files in an arm folder: `<case>-<n>.jsonl` (n from 1, run order in the eval JSON) and `result.json`.
- `evals/traces/` is gitignored.
- `caffeinate -i` only when `shutil.which("caffeinate")` finds it.
- Run checks: `uv run ruff format && uv run ruff check`, `uv run pyright`, `uv run pytest`.

## Review Focus

- Errored run (empty `tracePath`): skipped, no file, no crash.
- Trace path that no longer exists: skipped, no crash.
- `--baseline auto` reruns at several commits: each commit gets its own arm folder.
- Eval wrote no JSON (`ClickException`): nothing to keep, no empty folder left behind is fine either way.
- Linux / no `caffeinate`: argv unchanged.

---

### Task 1: Keep traces

**Files:**
- Modify: `scripts/bench.py` (`_run_arm`, `_run_baselines`, `run`; new `keep_traces`)
- Modify: `.gitignore`, `evals/README.md`
- Test: `tests/test_bench.py`

**Interfaces:**
- Produces: `keep_traces(eval_result: Mapping[str, object], dest: pathlib.Path) -> None`; `_run_arm(..., traces: pathlib.Path)` (new last parameter: the arm folder); `_run_baselines(..., traces: pathlib.Path)` (the run's base folder).

- [ ] **Step 1: Write failing tests** in `class TestKeepTraces`:
  - `test_happy_path`: eval JSON with case `"x"` and two runs with traces (contents `a`, `b`) plus one errored run (`_run(False, None, {})`) → `dest/x-1.jsonl` == `a`, `dest/x-2.jsonl` == `b`, no `x-3.jsonl`, `json.loads((dest / "result.json").read_text()) == result`.
  - `test_missing_trace_file_is_skipped`: `tracePath` points to a deleted file → no `x-1.jsonl`, `result.json` exists.
  - In `TestRun`, `test_traces_folder_per_arm`: `run --tag x --max-cost-usd 1 --baseline main` with `_FakeSubprocess` → `root/evals/traces/*/working-tree/result.json` and `root/evals/traces/*/main/result.json` both exist (one glob match each), and the output names the traces folder.
- [ ] **Step 2: Run** `uv run pytest tests/test_bench.py -k "KeepTraces or traces_folder" -n0` → FAIL (`keep_traces` undefined / folders missing).
- [ ] **Step 3: Implement.** `keep_traces` creates `dest` (parents), writes `result.json`, copies existing traces with `shutil.copyfile`. `_run_arm` calls it right after loading the JSON, before the `try`. `run` builds the base folder once after reading `commit` (`datetime.datetime.now().strftime("%Y-%m-%d-%H%M%S")`), passes `base / "working-tree"` to the current arm and `base` to `_run_baselines`, which passes `base / ref.replace("/", "-")` per `_run_arm` call; prints `traces: <path relative to root>` before `spent`. Add `evals/traces/` to `.gitignore`. README "Stored results": one paragraph on the traces folder.
- [ ] **Step 4: Run** `uv run pytest tests/test_bench.py -n0` → PASS.
- [ ] **Step 5: Commit** `feat: bench keeps traces and raw eval JSON`.

### Task 2: Prevent idle sleep

**Files:**
- Modify: `scripts/bench.py` (`_run_arm`), `evals/README.md`
- Test: `tests/test_bench.py`

**Interfaces:**
- Consumes: `_FakeSubprocess` matching on `argv`; it must ignore a leading `["caffeinate", "-i"]` when matching but keep recording the full argv.

- [ ] **Step 1: Write failing tests** in `class TestCaffeinate` (monkeypatch `bench.shutil.which`):
  - `test_prefix_when_available`: `which` returns `/usr/bin/caffeinate` for `"caffeinate"` → the recorded eval argv starts with `["caffeinate", "-i", "claude", "plugin", "eval"]`.
  - `test_no_prefix_without_caffeinate`: `which` returns `None` → eval argv starts with `["claude", "plugin", "eval"]`.
- [ ] **Step 2: Run** `uv run pytest tests/test_bench.py -k Caffeinate -n0` → first test FAILS.
- [ ] **Step 3: Implement** the prefix in `_run_arm`; update `_FakeSubprocess` to strip the prefix before matching; make existing `argv[:3] == ["claude", "plugin", "eval"]` assertions prefix-agnostic. README "Running": `caffeinate` keeps the Mac awake; closing the lid still sleeps it and ruins the run.
- [ ] **Step 4: Run** full checks (Global Constraints) → all pass.
- [ ] **Step 5: Commit** `fix: bench keeps the Mac awake during eval runs`.
