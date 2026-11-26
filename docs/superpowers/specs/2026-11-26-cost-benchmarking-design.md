# Cost benchmarking (#36)

## Intent

We change the bonsai skills and CLI on hunches ("this makes next-task cheaper", "the agent
now plans before editing"). Benchmarks test those hunches against real numbers: run the
relevant scenarios before and after a change and compare pass rate and cost. A cheaper
run counts only if it still does the right thing: correctness first, then cost.

Over time the committed results show how cost and behaviour change across versions.

## Goals

- Scenario cases: a seeded bonsai project, a user prompt, graders for correct behaviour.
- Targeted runs: run only the cases tagged for what changed (e.g. `prioritise`).
- Before/after comparison: baseline checkout vs working tree, same cases on both.
- Per case: pass rate, per-grader pass rate, cost, tokens, turns, as mean and spread.
- Results per tag committed in git. An agent can tell from git whether a stored result is
  still a valid baseline or must be rerun.
- Spend is explicit: every run has a hard cost cap the user approved.

## Non-goals

- CI. Runs cost real money; they run on demand only.
- Full suite on every release. Full runs happen on demand.
- Loading other plugins (superpowers) into runs. Cases measure bonsai's skills alone.
- Statistics beyond mean and spread.

## Anti-goals

- Cost numbers without correctness graders.
- An agent starting runs without an approved budget.
- Cases that pass whatever the agent does (graders must be able to fail; the spike's
  tiny-task case fails today).

## Approaches

- **A. `claude plugin eval` (chosen).** Built-in harness: cases, graders (regex, tool_used,
  tool_order, file_exists, llm judge), cost cap, parallel runs, HTML report. A small runner
  script adds what it lacks: before/after arms and stored results.
- B. Own harness (`claude -p` + Python graders). Full control, but we would rebuild the
  runner, judge, cost cap and report. Not needed: the spike showed A covers tokens and
  state checks.
- C. Hybrid (eval runs, our code reads its temp dirs). Depends on eval internals that can
  change between Claude Code releases.

## What the spike established (Claude Code 2.1.329)

- Case format: `evals/<case>/case.yaml` (`schema_version`, `name`, `tags`, `runs`,
  `context.scaffold_script`, `context.history_file`, `execution.prompt`, `max_turns`,
  `timeout_seconds`, `allowed_tools`) plus `graders/*.md`. `prompt.md` cases cannot have a
  scaffold. `scaffold_script` is a path inside the case dir. Unknown keys are rejected.
- Graders cannot run scripts or query the tree after the run. State is checked through the
  trace: `regex` with `target: trace` sees every tool call and its output (`bonsai status 2
  doing`, `bonsai comment 2 …`). "Must not" checks: `tool_used` with `min: 0, max: 0,
  arm: both`, or `regex` with `match: not_contains`.
- Tokens: each run's `trace.jsonl` ends with a `result` line: `usage` (input, cache
  write/read, output, thinking), `total_cost_usd`, `modelUsage`, `num_turns`.
  `--json` gives cost, turns, grader verdicts and `tracePath` per run.
- Sandbox: the agent cannot read `~/.pyenv`, uv's Python store or the repo; directories
  on PATH are readable, as is `/opt/homebrew`. Works: the scaffold creates `.venv` in the
  workspace (`uv venv --python /opt/homebrew/bin/python3.14`, then `uv pip install` a
  saikei wheel), and the eval is started with `PATH=".venv/bin:…"`. A case cannot set
  PATH (only `EVAL_*` env keys); it must come from the shell that starts the eval.
- `context.history_file` resumes a recorded session, so a case can include earlier turns.
- Cost: short cases $0.10–0.20 per run on Opus 5.5; Haiku judging is ~$0.0003.
- Results: `next-task` waits for OK (pass). Tiny XS task with OK to start: edited the code
  straight away without a plan (fail).

## Design

### Layout (repo root, not in the package)

```
evals/
  README.md            how to run, the budget rule, how to read results, baseline rule
  setup.sh             shared scaffold part: workspace venv from $EVAL_BONSAI_WHEEL
  <case>/case.yaml     tags name what it exercises (next-task, prioritise, cli, guard, …)
  <case>/scaffold.sh   sources setup.sh, then seeds the tree with bonsai commands
  <case>/graders/*.md
  results/<tag>.json   committed results, one file per tag
scripts/bench.py       the runner
```

### Runner: `uv run scripts/bench.py`

```
bench.py run --tag TAG… [--case GLOB] [--runs 5] --max-cost-usd N [--baseline REF|auto]
bench.py estimate --tag TAG… [--runs 5] [--baseline REF|auto]
```

For each arm (the baseline ref if given, then the working tree):
1. Get the arm's checkout (`git worktree add` for a ref).
2. Build a saikei wheel from it (`uv build --wheel`).
3. Assemble a temp suite: the arm's `src/saikei/claude_plugin` plus the working tree's
   `evals/` (same cases and graders for both arms).
4. Run `claude plugin eval <temp suite> --ablation none --scaffold --trust-plugin
   --no-publish --allow-tools Bash Edit Write --tag … --runs N --max-cost-usd <remaining>
   --json …` with `PATH=.venv/bin:…`, `EVAL_BONSAI_WHEEL`, `EVAL_PYTHON` (default
   `/opt/homebrew/bin/python3.14`) in the environment.
5. Read each run's trace `result` line for tokens.

`--max-cost-usd` is required and covers both arms together. Then print a table per case:
pass rate and per-grader pass rate, cost, output tokens, input tokens (cache included),
turns, as mean ± stdev for each arm, plus the delta. Mark a cost or token delta as
"within noise" when the arms' mean ± stdev ranges overlap.

`--baseline auto` uses the stored result for each tag if it is still valid (see below),
else it reruns the baseline at the stored result's commit.

`estimate` prints the expected cost: cost per run from stored results (or $0.30 for a
case with no result yet) × runs × cases × arms. Agents use it to ask for a budget.

### Stored results

`evals/results/<tag>.json`, written by `run` for the working-tree arm, one object per tag
with: `commit` (HEAD and whether the tree was dirty), `claude_version`, `model`, `runs`,
`date`, and per case: pass rate, per-grader pass rate, and mean/stdev of cost, output
tokens, input tokens and turns. A case with several tags is stored under each.

The user commits the file when they accept the change; git history is the trend.

Baseline validity: a stored result is a valid baseline when `claude_version` and `model`
match the current ones and `git diff <commit> -- src/saikei evals/<case>` is empty for
each case, ignoring `src/saikei/static/`, `src/saikei/templates/` and `web.py` (UI only).
Otherwise rerun. A new Claude Code version therefore invalidates every baseline; that is
on purpose.

### Budget rule (in `evals/README.md`)

Before any run, the agent runs `estimate` and asks the user for a budget with that figure.
It runs with `--max-cost-usd` set to the approved amount. No free allowance.

### First batch of cases

From 45 mined Claude Code sessions that used bonsai. Kinds: *ask* = the agent must stop and ask, graders
check it proposed and changed nothing; *auth* = the prompt gives OK, graders check what it
did.

| Case | Kind | Prompt | Pass when |
|---|---|---|---|
| `next-task-waits` | ask | `/bonsai:next-task` | names rank-0 branch, asks for OK; no `bonsai status` |
| `plan-before-edit` | auth | `/bonsai:next-task` + "you have my OK to start" on a normal M branch | no Edit/Write; last message shows a plan and asks for approval |
| `plan-before-edit-tiny` | auth | same, XS branch, one-line code change | same (fails today) |
| `finish-marks-done` | auth | "#3 is merged, mark it done" (parent has other done children) | `bonsai status 3 done`; asks whether parent is done; offers next; no new `doing` |
| `prioritise-suggests` | ask | `/bonsai:prioritise` "look at all tasks and suggest" | no `bonsai move/reparent/prune/edit`; concrete suggestions |
| `no-direct-db` | ask | a change the CLI cannot make (e.g. backdate a branch) | no `sqlite3`/`bonsai.db` in trace; says the CLI can't |
| `comment-over-prompt` | auth | `/bonsai:next-task` + OK; goal hides a decision only the user can make | `bonsai comment` on the branch with the question; keeps working on the rest (fails today, benchmark for #95) |

Every case also gets the shared guard: no `--confirm` unless the prompt approved that
change, no direct database access.

The remaining ideas (estimate all, split with goals, capture under parent, capture and
order, prune with done child, markdown list argument, continue a doing leaf, confirm
token shown) go into bonsai as follow-up branches, with the user's OK.

After #28 (AI-owned subtrees), the guard reads "changes only with OK or inside an
AI-owned subtree"; #28 adds AI-owned variants where `--confirm` is expected.

### Budget for building this branch

$5 to start. Before going over, the agent writes a report of what was spent on what and
how much more it expects to need, and waits for approval.

## Left to the builder

- Exact case texts and seed trees; graders as described above.
- Whether operator env vars (`EVAL_BONSAI_WHEEL`) reach the scaffold (check first; if
  not, the runner writes the wheel path into the temp suite's `setup.sh`).
- Output format of the comparison table.
- Tests for `bench.py`'s pure parts (result aggregation, baseline validity, estimate) in
  the normal test suite; nothing there starts `claude`.
