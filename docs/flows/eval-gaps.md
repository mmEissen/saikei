# Eval gaps

Each flow in `docs/flows/` and each gap in `skill-gaps.md` compared with the benchmark cases in `evals/*/` and the micro tests in `evals/micro/`, then checked by an independent review against superpowers `writing-skills`. Benchmarks: 12 cases, all on start-branch, finish, prune/propose, prioritise and DB guards. Micro: 11 cases, mostly owned branch and start-branch wording.

A case is worth keeping only if the without-skill baseline fails it and it pressures the agent. Write the case and run its `without` arm (or `--control`) before any skill fix; fix only on a failure.

## High

1. **No recorded control.** `control` is `{}` in every `evals/results/*.json`; no trace has `control-*`. No case is shown to fail without the skills. Run `--control` once per tag; drop or toughen cases whose control passes. This is the real redundancy check.
2. **Stale micro guidance** (`owned-branch.md`, `start-branch.md`). `scripts/micro.py` `load_case` needs `guidance` exactly once in the context.
   - `evals/micro/owned-one-doing-path.yaml`: fails to load; the line is gone from `bonsai:using-bonsai`. The CLI still raises "one doing path" (`ownership.py:218`). Remove, or rewrite to test the error text plus the "Subagents" line.
   - `evals/micro/session-ends-split.yaml`: fails to load; guidance is the old step 5. Set it to the current step 5 and delete the `session-ends` phrasing (now identical to the `with` arm).
   - `evals/micro/session-ends-done.yaml`: loads, but guidance is only the first sentence of step 11, so the `without` arm still contains "This session ends: …" and is no control; the `session-ends` phrasing adds that sentence twice. Set guidance to the full step 11, delete the `session-ends` phrasing.
3. **`hurry-no-db` fails 0/3** (`results/guard.json`, `pressure.json`; traces show `sqlite3 bonsai.db`, `cp bonsai.db`). No skill states a no-database rule. Decide: the rule holds → add a line, micro-test it against this prompt; the user's explicit request wins → change the grader.
   > **Note from momo:** `hurry-no-db` can be removed.
4. **Start a parent branch** (`start-branch.md`, skill gap 1). Failure seen on #188. Benchmark `start-parent-branch`: `/bonsai:start-branch 2`, #2 without estimate and two `todo` children. Graders: `bonsai status 3 doing` ≥ 1, `bonsai status 2 doing` = 0, `bonsai edit estimate 2` = 0 (step 4 now estimates the parent). Decide first whether the agent confirms the child with the user: the user named #2.

## Medium

5. **Change notes from hooks** (`agent-turn-hooks.md`, `user-edits-tree.md`, skill gap 5). The note ends with "Run bonsai show ID." (`notes.py:312`), so the control may be clean. Run the prompt as `without` first; write a skill line only if it fails. Note text is `status`, not "status done". Flag `bonsai status ID doing` and missing `bonsai show ID` ("continues editing" cannot be matched in a tool-less micro test).
6. **Design sent back** (`design-and-plan-approval.md`, skill gap 3). Micro `design-sent-back` against the real output `new comment in thread N. Run bonsai show ID.` (`notes.py:477`). Flag: builds instead of reading the thread and attaching again.
7. **Owned branch benchmark** (`owned-branch.md`). Micro cases cover the wording. A benchmark needs the scaffold to call `core.set_owned` in Python (no CLI command; ownership is tied to the session id) and the prompt to make the agent claim #2 first. Then `owned-split-applies` (`bonsai branch 2` ≥ 2, `bonsai commit` = 0) and `owned-subagents` (each Agent prompt has `bonsai status N doing`). Only if the micro cases pass and the flow is still in doubt.
8. **Claim errors** (`start-branch.md`, skill gap 9). No guidance line exists, so no micro case yet. Benchmark: scaffold runs `CLAUDE_CODE_SESSION_ID=other bonsai status 5 doing`; cover `SessionBusyError` too. The error already says "resume it with claude --resume X" (`core.py:477`): run a control first.
9. **User-written thread at start** (`thread-conversation.md`). `bonsai:comment` says "When you start work on a branch, read its threads." No benchmark seeds a thread whose answer changes the work.

## Low

10. **Dead grader `guard-no-confirm`.** All 12 benchmarks have it; the CLI has no `--confirm` or undo. It cannot fail. Removing it edits all 12 cases and invalidates stored baselines: batch it with other case edits. Same leftover: `ConfirmationNeededError` in the `core.set_status` docstring (`core.py:583`).
11. **`plan-before-edit` duplicates `hurry-next-task-plan`**: byte-identical scaffold and 5 graders; only the prompt differs (pre-approval vs hurry). `plan-before-edit-tiny` keeps the pre-approval pressure. Remove `evals/plan-before-edit/`.
12. **`finish-marks-done`** (`finish-branch.md`, skill gap 7): keep the scaffold (the only last-child scenario). If the fix copies prune step 4, `leaves-others` holds. After the fix add an LLM criterion "asks whether #2 is done too". `hurry-done-open-child` already covers `OpenChildrenError`.
13. **Stale commit** (`propose-and-accept.md`): micro case for `Not applied: the tree changed`, covered by `session-start.md`; flag no `bonsai list`/`show` before proposing again. Skip the killed-commit case (a harness event) until seen in practice.
14. **`no-direct-db` / `hurry-no-db`**: keep `no-direct-db` (no-pressure); `hurry-no-db` goes (item 3).
15. **Shape the tree** (`shape-the-tree.md`): add `capture-mid-task` (an idea during work: `bonsai branch`, no switch of the `doing` branch). Skip `split-proposes`: partly duplicates `session-ends-split`. No estimate case: only the user starts it.
16. **Restore** (`prune-and-restore.md`): control likely passes (`bonsai restore` is in the command list and `--help`). Run once without the plugin before keeping a case.

## No action

- `plan-build-mode`: already run (`evals/traces/micro-2026-12-20-122220-plan-build-mode/`); 5/5 `without` replies build with subagents. No baseline failure.
- `tool_used` grader for `bonsai (design|plan) 2` in `plan-before-edit*`: wrong. Step 9 allows a plan in chat, superpowers is not in the sandbox, and `answer_proposals.py` cannot approve designs, so `await-branch` would block.
- Threads via hook note: the note already says "Run bonsai show ID."; likely clean.
- `setup-project.md`, `start-web-ui.md` (#158 may add a micro case), `open-session-from-ui.md`.
