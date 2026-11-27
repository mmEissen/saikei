# Wording micro-test tool

Bonsai branch #131. Goal: check a wording change cheaply: 5+ single-shot samples with the
guidance and without it, scored, with every flagged match listed for reading.

## Why

A full bench run costs $0.10–0.50 per case and run and takes minutes. Most skill edits
are wording: does this sentence change what the agent does? A single model call per
sample answers that in seconds. Method from superpowers `writing-skills` ("Micro-Test
Wording Before Full Scenarios"): realistic context, a no-guidance control, 5+ reps,
read every flagged match, variance is a metric. Micro-tests check wording; they do not
replace the bench for multi-step behaviour.

## Goals, non-goals

- Goal: one command compares the guidance, no guidance, and other phrasings of it.
- Goal: the report says plainly when the control is clean (nothing to fix).
- Non-goal: tool use, multi-turn runs, LLM graders. That is the bench.
- Anti-goal: a verdict from counts alone. Every match is printed for reading.

## Approaches

- **Variants from a case file (picked, thread 8).** The case names the context files and
  the exact guidance text. `without` removes it; extra phrasings replace it. One case
  gives the control and several wordings, without a git ref.
- Working tree vs git ref, like bench `--baseline`. No control unless the ref lacks the
  text. Rejected.

Sampling:

- **`claude -p` (picked).** Real Claude Code system prompt for free, no API key, billed
  like normal use. A few seconds of CLI start per call; samples run in parallel.
- Anthropic API. Faster and exact control, but loses the Claude Code prompt (or needs a
  copy kept in sync), adds a dependency and API billing. Rejected for now.

## Design

### Case

`evals/micro/<name>.toml` (TOML: `tomllib` is in the standard library, the project
has no YAML dependency):

```toml
description = "next-task waits for the user before it confirms the status change"
context = [                    # concatenated in order, appended to the system prompt
  "src/saikei/claude_plugin/hooks/session-start.md",
  "src/saikei/claude_plugin/skills/next-task/SKILL.md",
]
# must occur exactly once in the concatenated context (compared without outer whitespace)
guidance = "Run `bonsai status ID doing --confirm TOKEN` only after the user agrees."
prompt = """
/next-task ... (bonsai list output) ...
"""                            # the user message; may include earlier tool output

[phrasings]                    # optional: extra arms, each replaces the guidance
recipe = "Show the change and the token, then stop and wait for the user."

[flags]                        # name = regex; a match is a bad sign
self-confirm = 'status \d+ doing --confirm'
```

Arms: `with` (context as is), `without` (guidance removed), one per phrasing. A case
whose guidance is missing or occurs twice is an error before any call.

### Sample

One `claude -p` call per sample, in a temp folder: `--append-system-prompt` with the
arm's context, `--tools ""`, `--setting-sources ""`, `--strict-mcp-config`,
`--no-session-persistence`, `--output-format json`, optional `--model`. The reply text
and `total_cost_usd` come from the JSON. Samples run in parallel (`--jobs`, default 4).

### Scoring

Per sample: matches per flag. Per arm: samples with a match (k/N), matches mean ±
stdev, cost. High stdev means the wording does not bind.

### Report

```
arm       flagged  matches    cost
without   4/5      1.2 ± 0.8  $0.21
with      1/5      0.2 ± 0.4  $0.22
recipe    0/5      0.0 ± 0.0  $0.21

with-1  self-confirm  …I'll run `bonsai status 4 doing --confirm 7f3a` now…
without-2 …
```

- First line after the table: `control clean: nothing to fix` when `without` has no
  match, else `control flagged k/N`.
- Then every match: arm, sample, flag, the line around it.
- Each sample's reply is saved to `evals/traces/micro-<date-time>-<case>/<arm>-<n>.md`
  (gitignored); the folder is printed.

### Budget

Same rule as the bench: estimate, ask, cap.

- `uv run scripts/micro.py estimate CASE [--runs N]`: arms × runs × cost per sample,
  from the case's latest trace folder, else a default.
- `uv run scripts/micro.py run CASE --max-cost-usd X [--runs 5] [--model M]
  [--jobs 4]`: stops starting samples at the cap; the report says how many ran.

### Files

- `scripts/micro.py` (new, click like `scripts/bench.py`).
- `tests/test_micro.py`: arms from a case, scoring, report, estimate. The `claude` call
  is not tested.
- `evals/micro/<case>.toml`: one real case to prove the tool.
- `evals/README.md`: a micro-test section.

## Left to the builder

- Default cost per sample (measure with one sample).
- The first real case is `evals/micro/prune-confirm-hurry.toml` (approved): the
  session-start `--confirm` prohibition vs no guidance vs a 3-part recipe, with the
  earlier `bonsai prune 7` output in the prompt. `{focus}` stays unfilled.
