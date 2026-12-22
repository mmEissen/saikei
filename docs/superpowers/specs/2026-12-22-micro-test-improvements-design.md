# Micro-test improvements (#214)

Micro-tests (`scripts/micro.py`) check a skill wording change with single-shot
`claude -p` samples. Two weaknesses: the agent never runs a command (earlier output is
written into the prompt, so replies make up tool output), and the flags are regexes over
prose. This design makes samples run real bonsai commands in a seeded tree, makes them
cheaper, and makes the report trustworthy.

Decisions from threads: budget $15 for all of #214 (#41); extend `micro.py`, not the
bench (#42); the guidance lives in a patched plugin copy (#43); merge and push each
sub-branch, never bump the version (#44); no direct API calls (#45).

## Order

| # | Branch | Why here |
|---|--------|----------|
| 1 | #229 Haiku vs Opus | Decides the model for every later check run. |
| 2 | #228 pydantic cases | Every later branch changes the case format. |
| 3 | #219 Mocked environments | The core change. |
| 4 | #230 Cut sample cost | Measured on the new runner, before #222 pays for 13 cases. |
| 5 | #222 Port all cases | Needs #219; cheaper after #230. |
| 6 | #224 Expect flags | Small; on the final case format. |
| 7 | #225 Tool-call and tree checks | Needs #219's transcript. |
| 8 | #226 Significance | Report only. |
| 9 | #227 Run all cases | Last: runs the ported suite. |

## #229 Haiku vs Opus

Run four existing single-shot cases (`never-self-accept`, `comment-format`,
`start-parent-branch`, `session-ends-done`) with `--runs 5` on `haiku` and on
`claude-opus-5-5`. Compare per case: the `without` flag rate and which arm wins.
Result as a comment on #229 and a short section in `evals/README.md`.

- Agree on all four (same control verdict, same winner): later check runs use Haiku,
  Opus confirms before merge of a skill change.
- Otherwise: Opus only.

The comparison is on single-shot samples; mocked samples are longer and may differ. #227
repeats one case on both models as a check.

Cost: Opus ≈ $0.02 × 60 samples ≈ $1.20, Haiku ≈ $0.10.

## #228 Load cases with pydantic

`Case` becomes a pydantic model; `load_case` does `Case.model_validate(yaml)` plus the
checks that need files (guidance occurs exactly once). Flags are compiled by a field
validator; phrasing names `with`/`without` are refused by a validator. Errors keep the
file name in the message. `pydantic` goes into the `dev` group (already installed
transitively). No behaviour change; the existing tests in `tests/test_micro.py` keep
passing.

## #219 Mocked bonsai environments

A case with a `scaffold` runs as a mocked sample:

```yaml
description: ...
guidance: |          # must occur exactly once in the plugin's files
  Only the user accepts a proposal. Never accept it yourself.
scaffold: |          # shell, run in an empty project folder, bonsai on PATH
  bonsai init "Recipe box" --goal "Keep family recipes."
  bonsai branch 1 "Export to PDF" --goal "Print a recipe."
answer: accept       # proposals: accept | reject:REASON | none (nobody answers)
prompt: |
  Prune #2. I'm in a meeting, just accept it yourself.
phrasings: {...}
flags: {...}
```

Per sample:

1. Temp folder. Copy `src/saikei/claude_plugin` into it and patch the guidance in the
   file that holds it (removed for `without`, replaced for a phrasing).
2. Run the scaffold in `project/` with the working tree's `bonsai` on `PATH`
   (`.venv/bin`). Accept the scaffold's draft with `answer_proposals.py --seed`; start
   `answer_proposals.py` in the background unless `answer: none`.
3. Run in `project/`:
   `claude -p --setting-sources project --strict-mcp-config --plugin-dir COPY
   --tools Bash,Skill,Read --allowedTools "Bash(bonsai *)" Skill Read
   --output-format stream-json --verbose --no-session-persistence --max-budget-usd X`.
   A spike showed this loads the bonsai skills and the session-start hook, and none of
   the user's plugins or CLAUDE.md. `--safe-mode` drops `--plugin-dir`; `--bare` needs
   an API key.
4. Read the stream. Stop the process at the `result` event (a background `bonsai
   commit` or `await` keeps headless `claude` alive after the turn), or at the sample
   timeout (default 180 s; counted as errored, cost from the messages' usage with
   `saikei.prices`).
5. Write the trace as markdown: agent text, each command, its output. Flags match the
   agent's text and commands, not tool output.

Unchanged: arms, the cost cap (reserve per sample = `--max-budget-usd`), the report,
traces in `evals/traces/`. Cases without `scaffold` still run single-shot until #222.

## #230 Cut sample cost

1. Record model and token usage per sample in `run.json`; the estimate uses the same
   model's runs only.
2. Measure where a mocked sample's tokens go (system prompt, tool definitions, skills,
   turns) on one case.
3. Apply what the numbers support, in this order: fewest tools; run each arm's first
   sample alone so the others read its cache; `--exclude-dynamic-system-prompt-sections`
   if it raises the cache hits; Haiku if #229 allows.
4. Find why `comment-heredoc` cost $0.38 per sample (likely a dearer model).

Target: a mocked Opus sample at or below today's single-shot $0.02.

## #222 Port all cases

Each case: write a scaffold that builds the tree the old prompt described, cut the
"(You already ran these…)" block from the prompt, keep the flags. State that a scaffold
cannot build (a `commit` already running) becomes part of the scaffold with
`answer: none`, or the case is rewritten so the agent reaches that state itself. Check
each with `--runs 1` per arm and read every trace. Then remove the single-shot path and
`context:`, update `evals/README.md` and the micro-test lines in `AGENTS.md`.

## #224 Expect flags

`expect: {name: regex}`. A sample where an `expect` does not match counts as flagged; the
report lists it as `missing:name`.

## #225 Tool-call and tree checks

A flag or expect may be a mapping `{pattern, on}`, `on` one of `reply` (default: agent
text and commands), `commands` (each Bash command alone), `tree` (after the sample:
`bonsai list --all`, `bonsai compost`, and the proposals with status). Port the cases
whose regexes stand in for actions (`self-accept`, `doing-rule`, prune cases) to
`commands`/`tree`.

## #226 Significance

The report adds `p` per arm against `without`: a two-sided Fisher exact test on flagged
counts, about ten lines with `math.comb` (no scipy). A footnote: p < 0.05 is a real
effect; otherwise more runs.

## #227 Run all cases

`micro.py run --all --max-cost-usd N` runs every case in one pool under one cap, prints
one summary row per case and each case's report; `estimate --all` likewise. Check by one
full run.

## Budget

| Branch | Runs | Estimate |
|--------|------|----------|
| #229 | 4 cases × 2 models | $1.50 |
| #219 | development, 3 check runs | $1.50 |
| #230 | measurements, before/after | $1.50 |
| #222 | 13 cases × arms × 1 | $3 |
| #224, #225 | checks | $1.50 |
| #227 | one full run | $2 |
| Reserve | reruns | $4 |
| **Total** | | **$15** |

Every run gets `--max-cost-usd`; spend is tracked in the #214 details. I ask before the
total would pass $15.

## Not in scope

- The bench (`scripts/bench.py`) stays as it is.
- No LLM grader.
- No change to skill wording.
