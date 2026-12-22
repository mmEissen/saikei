# Micro-test improvements: plan (#214)

Design: `docs/superpowers/specs/2026-12-22-micro-test-improvements-design.md`.

Each sub-branch: git branch `feat/micro-<topic>` from main, TDD in `tests/test_micro.py`
(the `claude` call stays faked in tests), `uv run ruff format && uv run ruff check`,
`uv run pyright`, `uv run pytest`, merge `--no-ff` into main, push, `bonsai status N done`.
No version bump. Spend per run goes into the #214 details.

## 1. #229 Haiku vs Opus ($1.50 cap)

1. `micro.py estimate` for the four cases on each model.
2. `micro.py run CASE --runs 5 --model haiku --max-cost-usd 0.30` per case.
3. Same with `--model claude-opus-5-5 --max-cost-usd 0.40`.
4. Table per case: control flagged, winning arm, stdev, cost per sample, for both models.
5. Comment on #229 with the table and the verdict; `evals/README.md`: one paragraph
   "Which model" with the verdict.

## 2. #228 pydantic cases

1. `pyproject.toml` dev group: `pydantic (>=2.14,<3)`; `uv sync`.
2. Test: a case missing `prompt` fails with the file name and the field; a bad regex
   names the flag; phrasing `with` is refused. Existing load tests unchanged.
3. `CaseFile(pydantic.BaseModel)` with the YAML fields (`extra="forbid"`), validators for
   flags and phrasing names; `load_case` validates, then joins context and checks the
   guidance count; `pydantic.ValidationError` → `CaseError` with the file name.

## 3. #219 Mocked environments ($1.50 cap)

1. Fields: `scaffold: str | None`, `answer: str = "accept"` (`accept`, `reject:…`,
   `none`); `context` optional when `scaffold` is set.
2. `patch_plugin(dest, guidance, replacement)`: copy the plugin, find the one file that
   holds the guidance (error for 0 or more than 1 occurrence across the plugin), write it
   patched. Tests on a temp plugin.
3. `prepare_project(folder, scaffold, answer)`: run the scaffold with `bash -e`, the
   working tree's `.venv/bin` first on `PATH`; `answer_proposals.py --seed`; start the
   answerer with `EVAL_PROPOSAL_ANSWER` unless `none`; return a handle that stops it.
   Test with a real scaffold (`bonsai init`, `bonsai branch`), no `claude`.
4. `read_stream(lines)`: stream-json events → `Transcript` (agent text, commands with
   outputs, cost, finished). Tests on recorded event lines (one real recording, trimmed,
   in `tests/data/`).
5. `mocked_sample(...)`: `Popen` of the `claude -p` command from the design, read lines,
   stop at `result` or timeout, render the trace markdown, flags over agent text and
   commands. Cost on timeout from usage via `saikei.prices.message_cost`.
6. `run` picks single-shot or mocked per case; the reserve per mocked sample is its
   `--max-budget-usd`.
7. One real case `evals/micro/mocked-never-self-accept.yaml`; run it `--runs 2`; read
   the traces.
8. `evals/README.md`: the mocked format.

## 4. #230 Cut sample cost ($1.50 cap)

1. `run.json` per sample: model, input, cache read, cache write, output tokens.
   `latest_cost` uses only runs of the requested model.
2. Measure one mocked case: tokens per turn, system prompt share. Note in #230.
3. Try each lever on that case, `--runs 3`, keep what cuts cost without changing
   verdicts: tool set, first-sample-alone caching, dynamic sections flag.
4. Look up the model of the `comment-heredoc` run; note the answer.
5. README: what a sample costs now, per model.

## 5. #222 Port all cases ($3 cap)

1. Per case in `evals/micro/`: scaffold, prompt without the fake-output block, `answer`.
2. `--runs 1` per case and arm, read every trace; fix a scaffold where the agent sees a
   different state than intended.
3. Remove the single-shot path, `context`, `--append-system-prompt`; tests updated.
4. README and the micro-test lines in `AGENTS.md`.

## 6. #224 Expect flags

1. Field `expect: dict[str, Pattern]`; a sample is flagged if an expect is missing;
   `Match(flag="missing:name", line="")`. Tests on `find_matches` and the report.
2. Add expects to the cases where a dodge is likely (comment-format, start-branch-no-id).

## 7. #225 Tool-call and tree checks ($1.50 cap, shared with #224)

1. `Flag = Pattern | {pattern, on}`; `on` in `reply|commands|tree`. Tests.
2. After the sample, before the answerer stops: `bonsai list --all`, `bonsai compost`,
   proposals with status → tree text, saved as `ARM-N.tree.txt`.
3. Port `never-self-accept`, `doing-rule`, the `owned-*-applies` and `session-ends-*`
   flags to `commands`/`tree` where they stand for an action. `--runs 1` check.

## 8. #226 Significance

1. `fisher_p(a_flagged, a_n, b_flagged, b_n)` with `math.comb`, two-sided; tests against
   known values (0/5 vs 5/5 → 0.0079; 0/5 vs 3/5 → 0.1667).
2. Report column `p` (blank for `without`); footnote line.

## 9. #227 Run all cases ($2 cap)

1. `run --all` and `estimate --all`: all cases' samples in one pool under one cap,
   samples ordered case, sample number, arm, so a cap stop keeps arms balanced.
2. Summary table (case, control, best arm, p, cost), then each report.
3. One full run; also one case on the other model as the #229 check.
4. README.
