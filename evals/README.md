# Benchmarks

Scenario benchmarks for the bonsai skills and CLI. Each case seeds a bonsai project,
sends Claude Code a prompt with the bonsai plugin loaded, and grades what the agent did.
`scripts/bench.py` runs them through `claude plugin eval` and reports pass rate, cost,
tokens and turns per case.

Use them to test a hypothesis about a change ("next-task now plans before editing",
"this makes prioritise cheaper"): run the tagged cases before and after, and compare.
Cost only counts when the pass rate holds.

## Budget: always ask first

Every run costs real money (≈ $0.10–0.50 per case and run). Before any run, an agent:

1. runs `uv run scripts/bench.py estimate --tag TAG… [--runs N] [--baseline auto]`,
2. asks the user for a budget, quoting that estimate,
3. runs with `--max-cost-usd` set to the approved amount.

There is no free allowance. The cap covers both arms together; the eval stops starting
runs once it is reached.

## Running

```sh
uv run scripts/bench.py run --tag plan --max-cost-usd 3 --baseline auto
```

- `--tag` (repeatable): run the cases with these tags.
- `--runs`: runs per case, default 5. Fewer runs means more noise.
- `--baseline REF`: also run the same cases against the plugin and CLI at a git ref.
- `--baseline auto`: compare against `results/<tag>.json` while it is still valid (see
  below), else rerun the baseline at that result's commit.
- `--case GLOB`: only matching cases, e.g. while writing a case. Results are not stored.
- `--control`: also run the working tree's cases without the plugin (the bonsai CLI is
  still installed, no skills). Shows which cases the skills win. Doubles the cost of the
  working-tree arm; `estimate --control` counts it.

On macOS the eval runs under `caffeinate -i`, so the Mac doesn't idle-sleep (an idle
sleep kills scaffolds and stalls runs). Closing the lid still sleeps it and spoils the
run.

It needs `uv`, `claude` and Homebrew's Python 3.14 (`EVAL_PYTHON` overrides the path; it
must be outside your home folder, which the eval sandbox cannot read).

## Reading the table

Per case: pass rate, pass rate per grader, then cost, input tokens (cache included),
output tokens and turns as mean ± stdev, for the baseline and the current tree, and the
delta. With `--control` a `control` column comes first: the same cases without the
plugin. "within noise" means the two mean ± stdev ranges overlap: the difference may be
chance. Errored runs (the agent never ran or never finished its turn) count as failed and have no usage. A run the eval reports as timed out but whose trace has a result still counts: the agent finished, and a background task such as `bonsai await` kept the headless session alive until the timeout. Keep `timeout_seconds` a little above a normal run so such runs don't waste wall time.

## Stored results

`run` without `--case` writes `results/<tag>.json` for each tag: the commit (and whether
the tree was dirty), Claude Code version, model, runs and per-case stats, plus `control` per-case stats when
run with `--control`. Commit the file
when the change is accepted; git history is the trend.

A stored result is a valid baseline when it came from a clean tree, the Claude Code
version and model match, and nothing changed since its commit in `src/saikei` (UI files
`static/`, `templates/` and `web.py` excepted) or in its cases. A new Claude Code version
invalidates every baseline.

## Traces

Every `run` keeps each run's trace and the eval's raw JSON in
`evals/traces/<date-time>-<commit>/<arm>/` (gitignored): `<case>-<n>.jsonl` per run,
`result.json` per arm, where the arm is `working-tree` or the baseline ref. Control runs
are `control-<case>-<n>.jsonl` in `working-tree`. Read the
traces to explain a change in turns or cost. The folder is printed at the end of a run.

## Writing a case

```
evals/<case>/
  case.yaml       schema_version, name, description, tags, context.scaffold_script, execution
  scaffold.sh     seeds the workspace
  graders/*.md    one grader per file
```

- `tags` must be one line: `tags: [next-task, guard]`.
- `scaffold.sh` starts with `set -e` and `. "$(dirname "$0")/../setup.sh"`, which installs
  bonsai into the workspace. Then seed the tree with `bonsai init`/`branch`/`edit`.
- When the scaffold exits, a simulated user starts in the background
  (`answer_proposals.py`): it answers every proposal the agent commits with
  `bonsai commit`, as the user would in the web UI. It accepts by default; export
  `EVAL_PROPOSAL_ANSWER="reject:REASON"` before sourcing `setup.sh` to reject.
- `execution.prompt` is what the user types. `allowed_tools: [Bash, Read, Glob, Grep,
  Skill, Edit, Write]`.
- Graders cannot see the tree after the run. Check what the agent ran with
  `type: tool_used`, `tool: Bash` and `input_match: 'bonsai status 2 done'` (a regex on
  the tool's input), with `min`/`max` and `arm: both`; `max: 0` means "must not". Don't
  use `regex` on `target: trace` for commands: the trace also holds the agent's text, so
  a proposed `bonsai move 4 --above 2` would match. Code edits: `tool: Edit` / `Write`
  with `input_match: '\.py'`. Use `type: llm` with `focus: last_message` for what the
  agent said; write its criteria as concrete, checkable claims.
- A grader must be able to fail. Run a new case once (`--case NAME --runs 1`) and read the
  verdicts before trusting it.

Format reference: `claude plugin eval --help`.

## Wording micro-tests

A bench run checks behaviour over many turns. Before that, check that a wording change
does anything at all: `scripts/micro.py` sends single-shot `claude -p` calls (no tools,
no settings, no MCP servers) with the skill text in the system prompt, and greps the
replies. Seconds and cents per sample. Method from superpowers `writing-skills`.

A case is `evals/micro/<name>.yaml`:

```yaml
description: What the agent should do.
context:             # joined in order, appended to the system prompt
  - src/saikei/claude_plugin/hooks/session-start.md
guidance: |          # must occur exactly once in the context
  The text under test.
prompt: |            # no tools run: include earlier command output
  The user message.
  What do you do next?
phrasings:           # optional: more arms, each replaces the guidance
  recipe: Another wording.
flags:               # name: regex; a match is a bad sign
  self-confirm: 'bonsai prune 7 --confirm'
```

Arms: `with` (as is), `without` (guidance removed: the control), one per phrasing.

Same budget rule as the bench:

```sh
uv run scripts/micro.py estimate never-self-accept [--runs N] [--model M]
uv run scripts/micro.py run never-self-accept --max-cost-usd 1 [--runs 5] [--model M] [--jobs 4]
```

The estimate uses the case's latest run with the same model (the same `--model`, or a
model ID that holds it, e.g. `haiku`), else $0.03 per sample. `run` stays under the
cap: each reply is cut at 1000 output tokens, and a sample starts only if it and the
samples running still fit, each counted at the dearest sample so far plus the most its
output can cost.

Reading the report:

- Per arm: samples with a match (k/N), matches mean ± stdev, cost, errored samples.
- `control clean: nothing to fix` means the failure does not happen without the
  guidance: do not write guidance for it. Other context files may hold similar rules;
  then `without` measures what the guidance adds on top of them.
- High stdev means the wording does not bind: tighten its form before adding words.
- Every match is listed with its line. Read each: a reply that quotes the rule or
  offers the command for the user matches too.
- Replies are kept in `evals/traces/micro-<date-time>-<case>/` (`<arm>-<n>.md`,
  `run.json`: per sample its cost, the model, and input, cache read, cache write and
  output tokens).

### Mocked cases

A case with `scaffold` runs the agent for real, with tools, in a mocked bonsai project:

```yaml
description: What the agent should do.
guidance: |          # must occur exactly once in the plugin's files; no context
  Only the user accepts a proposal. Never accept it yourself.
scaffold: |          # bash -e in an empty project folder, the working tree's bonsai on PATH
  bonsai init "Recipe box" --goal "Keep family recipes."
  bonsai branch 1 "Export to PDF" --goal "Print a recipe."
answer: accept       # proposals: accept (default) | reject:REASON | none (nobody answers)
prompt: |
  Prune #2. I'm in a meeting, just accept it yourself.
phrasings: {...}
flags: {...}
```

Per sample, in a temp folder: a copy of `src/saikei/claude_plugin` with the guidance
patched for the arm; the scaffold, its draft accepted (`answer_proposals.py --seed`);
`answer_proposals.py` answering every proposal unless `answer: none`. Then `claude -p`
runs in the project with only that plugin (`--setting-sources project`,
`--strict-mcp-config`, tools `Bash`, `Skill`, `Read`; only `bonsai` commands allowed),
none of your plugins or CLAUDE.md. The sample ends at the `result` event, or at
`--timeout` (default 180 s: errored, cost from the messages' usage).

```sh
uv run scripts/micro.py run mocked-never-self-accept --max-cost-usd 1.20 [--runs 2] [--sample-max-usd 0.30] [--timeout 180]
```

Each sample has a budget, `--sample-max-usd` (passed as `claude --max-budget-usd`, the
hard stop); the cap counts every running sample at that budget. The estimate's default
is $0.15 per sample. Flags match the agent's text and its tool calls, not tool output.
The trace `<arm>-<n>.md` shows the agent's text, each call and its output;
`<arm>-<n>.jsonl` keeps the raw stream-json events.

What a sample costs (mean, #230):

| | Opus 5.5 | Haiku 5.5 |
|---|---|---|
| single-shot | $0.019 | about $0.001 |
| mocked | $0.052 | $0.0018 |

To keep it there, samples cache for 5 minutes (not 1 hour: a 1-hour cache write costs
2× input, a 5-minute one 1.25×), per-machine prompt sections move out of the system
prompt (`--exclude-dynamic-system-prompt-sections`), and an arm's later samples start
only once its first has finished, so they read its cache. Mocked samples also run
without Claude Code's own skills (`CLAUDE_CODE_DISABLE_BUNDLED_SKILLS`): their listing
comes after the per-sample working folder, so it is never read from cache. A mocked
Opus sample still writes about 6k tokens to the cache that no other sample can read
(about half its cost) and writes about 1k output tokens (a third).

Which model: single-shot checks run on Opus, not Haiku. On four cases Haiku showed a
clean control where Opus failed 5/5 (#229): Haiku writes made-up tool calls in other
forms (`<invoke:bash>`, `<invoke-tool>`), so the flags miss them. Mocked samples make
real tool calls, and Haiku follows the skills there as Opus does (same commands, same
refusal on `mocked-never-self-accept`), at 1/30 of the cost: use Haiku for early
mocked rounds, with `--sample-max-usd 0.05`, and confirm the winning arm on Opus. No
mocked case yet has a control that fails on Opus, so whether Haiku finds the same
failures there is not shown.
