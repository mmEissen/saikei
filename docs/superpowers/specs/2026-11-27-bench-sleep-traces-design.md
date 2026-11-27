# Bench: no sleep failures, keep traces (#126)

## Intent

Bench runs must give usable results, and each run's trace must survive, so a change in
turns or cost can be explained by reading what the agent did.

Batch 1 of the #122 bench lost 5 runs to `scaffold failed (exit null)` and stalled
others for 7–30 minutes. `pmset -g log` shows the Mac idle-sleeping on battery from
09:43 to 11:35; every failed or stalled run falls in that window, and the baseline arm
that ran afterwards was clean. `bench.py` then deleted every kept run directory, so
the traces that could explain the +3–5 turns were gone.

## Goals

- A bench run on macOS does not let the machine idle-sleep.
- Every run's `trace.jsonl` and the arm's raw eval JSON are kept after the run.

## Non-goals

- Merging batches (`--add`). Keeping the raw JSON makes it possible later.
- Surviving a closed lid or a manual sleep: documented, not prevented.

## Approaches

- **`caffeinate -i` around the eval (picked).** The OS tool for this; prevents idle
  sleep on battery too; one argv prefix.
- Detect sleep and abort the run: more code, and the run is lost anyway.

For traces:

- **Copy into a gitignored `evals/traces/` folder (picked).** Durable, one place,
  survives reboots.
- Commit traces: large and noisy in history.
- Keep the eval's temp directories: read-only, scattered under `/tmp`, lost on reboot.

## Design

- `_run_arm` prefixes the `claude plugin eval` argv with `caffeinate -i` when
  `caffeinate` is on `PATH` (macOS).
- Before `remove_kept_dirs`, `keep_traces(eval_result, dest)` copies each run's trace
  to `dest/<case>-<n>.jsonl` (n from 1) and writes the eval JSON to `dest/result.json`.
  Runs without a trace (errored) are skipped.
- `dest` is `evals/traces/<YYYY-MM-DD-HHMMSS>-<short commit>/<arm>/`, where arm is
  `working-tree` or the baseline ref (slashes replaced). One timestamp per `run` call.
  `run` prints the folder at the end.
- `evals/traces/` is gitignored. README: traces section, and the lid-closed caveat.

## Left to the builder

Names of helpers, test layout in `tests/test_bench.py`.
