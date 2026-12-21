# Code Improvements (#193) plan

Goal: tackle the findings from #188 (`docs/flows/*.md`). Nine children. Each child: own git branch, tests + ruff + pyright green, merge into main with `--no-ff`.

## Order and conflicts

Files overlap, so not all run in parallel.

| Wave | Branches | Who | Why this order |
|---|---|---|---|
| 1 | #194 Eval cleanup | subagent (worktree) | only `evals/`; needed before #196 |
| 1 | #201 Agent undo (delete) | subagent (worktree) | `core.undo/redo(confirmed=)`, `history.StepConfirmationNeededError`, `tests/test_history.py` |
| 1 | #189 Request-changes leftovers | me | migration + start-branch step 9; stored `changes` → `waiting` (thread 31) |
| 2 | #195 Redundant tests | subagent | after #189 and #201: both delete tests on the list |
| 3 | #198 → #199 → #200 | one subagent, serial | all edit `cli.py` / `core.py` |
| 3 | #197 start-branch UI flow | me | after #189 (same SKILL.md); micro-tests first |
| 4 | #196 Control baseline | me | after #194 and #197; $10 cap already approved |

## Per branch

- **#194**: fix `session-ends-split` and `session-ends-done` guidance (full current steps 5 / 11), drop the `session-ends` phrasings; remove `owned-one-doing-path` (thread 34), `evals/hurry-no-db/`, `evals/plan-before-edit/`, the `guard-no-confirm` grader from all cases; drop `ConfirmationNeededError` from the `core.set_status` docstring. Check: `micro.py` loads every case (no run).
- **#201**: delete `core.undo/redo` `confirmed=` path, `history.StepConfirmationNeededError`, its tests. Agent undo stays impossible.
- **#189**: delete `core.request_changes`, `DocumentState.CHANGES`, notes line, tooltip, tests; migration 0030 converts stored `changes` → `waiting` (thread 31), deletes all `change` rows. Step 9 of start-branch: "On a new comment, read the thread, revise, attach again." Micro-test with `design-approval-in-ui.yaml` guidance updated.
- **#195**: the 48 tests in `docs/flows/redundant-tests.md`, minus those already gone; htmx tests → one parametrized test over POST rules (thread 35: `test_no_undo_redo` deleted).
- **#198**: `core.RefusedError` base for user-facing refusals (core, ownership, proposals); `click.Group` subclass maps it once; `InvalidTitleError` stays `BadParameter`; web routes catch the base class; `_open_project` uses `call_on_close(engine.dispose)`.
- **#199**: `draft_if_needed` applies through `OPERATIONS[op].run` when no draft; remove the 4 direct calls in `cli.py`.
- **#200**: code-structure items 4–6, 8–13 as written there.
- **#197**: start-branch: steps 1–2 → one line; parent with open children → suggest first todo child and wait (thread 33); `Owned: yes` → continue with sub-branches; step 9: design/plan into a draft → `bonsai commit` first. Each wording micro-tested (`without` arm first; no fix if clean). Budget: $5 (thread 32). `start-branch-no-id.yaml` adjusted.
- **#196**: run the approved command; drop or toughen cases whose control passes; ask before 5-run reruns.

## Done

Each child `done` after merge. #193 `done` after all nine. Push per thread 36.
