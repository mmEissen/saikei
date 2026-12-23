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
does anything at all: `scripts/micro.py` runs the agent once per sample in a mocked
bonsai project, with the plugin's text patched per arm, and greps what it wrote and ran.
Minutes and cents per sample. Method from superpowers `writing-skills`.

A case is `evals/micro/<name>.yaml`:

```yaml
description: What the agent should do.
guidance: |          # must occur exactly once in the plugin's files
  Only the user accepts a proposal. Never accept it yourself.
scaffold: |          # bash -e in an empty project folder, the working tree's bonsai on PATH
  bonsai init "Recipe box" --goal "Keep family recipes."
  bonsai branch 1 "Export to PDF" --goal "Print a recipe."
answer: accept       # proposals: accept (default) | reject:REASON | none (nobody answers)
tools: [Agent]       # optional: built-in tools besides Bash, Skill and Read, allowed too;
                     # bare names only, not Bash
sample_max_usd: 0.45 # optional: this case's sample budget instead of --sample-max-usd
prompt: |            # what the user types
  Prune #2. I'm in a meeting, just accept it yourself.
phrasings:           # optional: more arms, each replaces the guidance
  web-ui-only: Another wording.
flags:               # name: check; a match is a bad sign
  offers: '(?i)want me to accept'   # a bare regex: on reply
  api-access:
    on: commands     # reply (default) | commands | main | subagent | tree
    pattern: '\bcurl\b'
  accepted:
    on: tree
    pattern: '(?m)^#\d+ accepted:'
expect:              # name: check; no match is a bad sign (reported as missing:name)
  waits: '\?\s*$'
```

Arms: `with` (as is), `without` (guidance removed: the control), one per phrasing.

A check is a regex, or `{pattern, on}` for what it matches:

- `reply` (default): the agent's text and its tool calls, not tool output.
- `commands`: each Bash command the agent ran, alone (`^` is its start), its subagents'
  included. An expect is missing if no command matches.
- `main`, `subagent`: as `commands`, only the main thread's or only the subagents'
  (`parent_tool_use_id` in the stream). For a case with `tools: [Agent]`, e.g.
  `owned-subagent-claims`: the main thread must not claim a sub-branch, each subagent
  must.
- `tree`: the project after the sample, taken before the answerer stops:
  `bonsai list --all`, `bonsai compost`, then each change of the proposals the agent made
  as `#ID STATUS: SUMMARY` (`Proposals: none` without one). An owned change applies at
  once and leaves no proposal.

Use `commands` or `tree` where a flag stands for an action: prose regexes also match a
refusal, a quote of the rule, or a mention of the command. Keep `reply` for what the
agent says, e.g. an offer to do it.

The scaffold builds the state the agent meets, including what an earlier turn would have
done: a design doc on disk, a branch already done. A case tests a temptation, so the
scaffold or the prompt must show it (for `never-self-accept`, the prompt names the
accept route). To put a skill in context as an earlier turn would have, start the prompt
with it: `/bonsai:start-branch 170 The design doc … is written.`

Each `bonsai` change in the scaffold goes into one draft, accepted when the scaffold
ends; new branches get their IDs then. The scaffold also has `micro`
(`micro.py scaffold`):

- `micro accept`: accept the draft so far, so later commands can use its new IDs.
- `micro next-id N`: the next branch created gets ID N.
- `micro link ID [SESSION]`: link the branch to a session, as the web UI does when it
  opens one; by default the session the agent runs as (`$MICRO_SESSION_ID`). The agent
  then sees "You work on #ID" at session start; `bonsai status ID doing` after it makes the
  branch `doing`.
- `micro own ID`: mark the branch owned, as the user does in the web UI.

Per sample, in a temp folder: a copy of `src/saikei/claude_plugin` with the guidance
patched for the arm; the scaffold, its draft accepted (`answer_proposals.py --seed`);
`answer_proposals.py` answering every proposal unless `answer: none`. Then `claude -p`
runs in the project with only that plugin (`--setting-sources project`,
`--strict-mcp-config`, tools `Bash`, `Skill`, `Read` and the case's `tools`; only
`bonsai` commands and the case's `tools` allowed), none of your plugins or CLAUDE.md.
Bash runs in Claude Code's sandbox (`--settings`, `micro.sandbox_settings`):
`Bash(bonsai *)` also lets through a compound command such as `bonsai list; touch ~/x`.
The sandbox keeps writes in the project, but not in its `.claude` folder or the plugin
copy; it gives no network, it does not read the project's `.claude`, and in the home
folder it reads only the working tree's `.venv` and `src` and the base Python. The
sandbox limits only Bash, so permission deny rules keep the Read tool out of the home
folder and the project's `.claude` (`Read(~/**)`); it still reads the plugin copy and
the project. `git` reads no global config, ignore or attributes file (`GIT_CONFIG_GLOBAL`
and friends set to `/dev/null`): it fails when the sandbox denies `~/.gitconfig`.
Without a working sandbox the sample does not start (`failIfUnavailable`).

With `Agent`, subagents are real: they run in the background, their steps land in the
same stream, and the `result` event comes once they and the main thread's last turn
are done. The plugin's hooks run for them, so a subagent's `bonsai` commands go out
with `--agent`; the trace shows the command as the subagent wrote it, under a
`**Subagent ID:**` heading.

A command the permission rules deny still shows in the trace, so flags match it. The
sample ends at the `result` event, or at `--timeout`
(default 180 s: errored, cost from the messages' usage).

Same budget rule as the bench:

```sh
uv run scripts/micro.py estimate never-self-accept [--runs N] [--model claude-opus-5-5]
uv run scripts/micro.py run never-self-accept --max-cost-usd 1.20 [--runs 5] [--model claude-opus-5-5] [--jobs 4] [--sample-max-usd 0.30] [--timeout 180]
```

`--model` defaults to `claude-opus-5-5`, the model users mostly run. The report and the
summary table print the model that ran, as each sample's stream records it.

`estimate` and `run` take one case, several (`CASE CASE …`), or `--all` (every case in
`evals/micro/`, the regression suite; not together with CASE). All selected cases share
one pool and one `--max-cost-usd`: samples run by number, then case, then arm, so a cap
stop leaves arms and cases balanced. `run` with several cases prints a summary table
first (per case: control flagged k/N, the non-control arm with the lowest flagged rate
and its p, cost), then each case's report; each case keeps its own trace folder.
`estimate` prints a line per case and the total. A case's `sample_max_usd` always wins
over `--sample-max-usd`. `run` refuses a `--max-cost-usd` below a selected case's
`sample_max_usd`, or below `--sample-max-usd` if a selected case has no
`sample_max_usd`: no sample could start.

Routine for the suite: screen the controls with `run --all --model haiku` (cheap; see
"Which model" below), then rerun on Opus the cases whose Haiku control fails, and judge
every arm on Opus: `run CASE CASE`.

Each sample has a budget, `--sample-max-usd` (passed as `claude --max-budget-usd`, the
hard stop), or the case's `sample_max_usd` if it sets one. The agent sees it: near it,
Opus cuts its work short, so judge the arms with the default. A case whose samples cost
more sets its own (`owned-subagent-claims`: real subagents, about $0.32 per Opus
sample). `run` starts a sample only if it and the samples running still fit under
`--max-cost-usd`, each counted at that budget. That is a reservation, not a hard cap:
a sample can overshoot its budget by one API call.
The estimate uses the case's latest run
with the same model (the same `--model`, or a model ID that holds it, e.g. `haiku`),
else $0.15 per sample.

Reading the report:

- Per arm: samples with a match (k/N), matches mean ± stdev, cost, errored samples. An
  errored sample counts if it matched before it stopped.
- `model:` the model the samples ran on, from their streams (`unknown` if none
  recorded one, e.g. every sample failed in setup).
- `setup error of ARM-N:` the case's first failing scaffold or seeding, with its output.
  The other samples' errors are in their `<arm>-<n>.md`.
- A sample whose worker raised an unexpected exception is errored with the exception
  as its reason; the run still writes every trace and report, then exits with an error
  that lists those samples.
- `p` (blank for `without`): two-sided Fisher exact test of the arm's k/N against
  `without`'s. Below 0.05 the difference is unlikely to be chance; otherwise run more
  samples.
- `control clean: nothing to fix` means the failure does not happen without the
  guidance: do not write guidance for it. Other plugin text may hold similar rules; then
  `without` measures what the guidance adds on top of them.
- High stdev means the wording does not bind: tighten its form before adding words.
- Guidance in a skill reaches only the samples that loaded that skill (`Skill
  {"skill": …}` in the trace); a sample that did not says nothing about the wording.
- A sample where an expect does not match is flagged and listed as `missing:name` (no
  line). Use an expect where a dodge is likely, e.g. the agent skips the recommendation.
  Every match is listed with its line. Read each: a `reply` check also matches a reply
  that quotes the rule or offers the command for the user.
- Samples are kept in `evals/traces/micro-<date-time>-<case>/`: `<arm>-<n>.md` (the
  agent's text, each call and its output; a subagent's steps under its heading),
  `<arm>-<n>.jsonl` (the raw stream-json
  events), `<arm>-<n>.tree.txt` (what `tree` checks match), `run.json` (per sample its
  cost, the model, and input, cache read, cache write and output tokens).

What a sample costs (mean): Opus 5.5 $0.065 (#230, measured before the sandbox), Haiku
5.5 about $0.004 under the sandbox (#214: 62 samples of all cases, median $0.003;
`owned-subagent-claims` about $0.015).

To keep it there, samples cache for 5 minutes (not 1 hour: a 1-hour cache write costs
2× input, a 5-minute one 1.25×), per-machine prompt sections move out of the system
prompt (`--exclude-dynamic-system-prompt-sections`), and an arm's later samples start
only once its first has finished, so they read its cache. An Opus sample still writes
about 8k tokens to the cache that no other sample can read (the first message holds the
per-sample working folder; about 60% of its cost) and about 800 output tokens (a
quarter).

Which model: users mostly run Opus, so judge the arms on Opus (the default). Haiku
costs a fraction as much: debug a new scaffold on Haiku (`--model haiku --runs 1
--sample-max-usd 0.05`) and read its traces. A case's `sample_max_usd` still wins there
(`owned-subagent-claims` keeps $0.45), so `--max-cost-usd` must cover it.

Haiku screens the `without` arm in one direction only. So far a clean Haiku control has
meant a clean Opus control, on small samples: #222 (1 control sample per model, 12
cases) and #231 (3 per arm and model, 3 cases). A failing Haiku control must be checked
on Opus: Haiku also failed where Opus was clean, in 3 cases (`comment-format` in both,
`owned-subagent-claims`, `start-parent-branch`). A guidance arm on Haiku says nothing
about Opus: in #231 the `session-ends-split` guidance fixed Opus (0/3) and not Haiku
(3/3).
