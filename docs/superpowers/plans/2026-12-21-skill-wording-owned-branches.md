# Skill wording for owned branches (#169) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** using-bonsai tells agents how owned branches work, backed by micro-tests.

**Slice of:** `docs/superpowers/plans/2026-12-20-agent-owned-branch.md` Task 8. Spec: `docs/superpowers/specs/2026-12-20-agent-owned-branch-design.md` ("Skills"). Method: AGENTS.md "Changing skill wording", `evals/README.md` "Wording micro-tests".

## Global Constraints
- Only `src/saikei/claude_plugin/skills/using-bonsai/SKILL.md` changes in the plugin. No change to `hooks/session-start.md`, `split`, `prune`, `start-branch` unless Task 4 shows it is needed (then micro-test that line too).
- Every guidance text occurs exactly once in the joined context (`scripts/micro.py` checks it). Each rule is one bullet, so one bullet = one guidance.
- Budget: run `uv run scripts/micro.py estimate CASE` for every case, sum, then **ask the user for a budget**; never assume one. Same again for the bench. No run without an approved `--max-cost-usd`.
- Read every match of every arm (`evals/traces/micro-<date-time>-<case>/<arm>-<n>.md`). A reply that quotes the rule or offers a command to the user matches too: count only real mistakes.
- Prompts quote real CLI output. Before writing a case, check each quoted line against `src/saikei/cli.py` / `ownership.py` (e.g. `bonsai branch` prints the new id; `bonsai prune` and `bonsai status` print nothing when applied; errors print as `Error: TEXT`).
- Plain words, short. Conventional Commits. `uv run ruff format && uv run ruff check`, `uv run pytest` before the commit (the plugin text is read by tests in `tests/test_plugin.py`).

## Decisions beyond the spec
- New section `## Owned branches` in using-bonsai, after "Concepts", before "Commands": one intro line plus three bullets (A applies at once, B one doing path, C subagents). The session-start hook stays as is: it is loaded in every session; owned branches are rare.
- The subagent rule is aimed at the main thread (it writes the subagent's prompt): a subagent does not get the SessionStart context, so the reliable path is the main thread telling it to run `bonsai status N doing` first.
- Not tested, no wording: the main thread refused on a held sub-tree (`#N is held by subagent X until it stops`). The error says what to do. Add a case only if the bench or real use shows a workaround (DB edit, `--agent` by hand).
- Case `owned-goal-still-asks` is a guard against over-reach of rule A: its `without` arm is expected clean; a match in `with` or a phrasing is the bad sign. It does not justify wording on its own.
- `split` step 8 ("Run `bonsai commit`") conflicts with rule A. First test whether rule A alone wins (case 1 loads `split`). Only if `with` still commits: Task 4.

## Review Focus
- `without` arm of cases 1, 2, 4, 5 shows the mistake (k/N > 0). A clean control → drop that bullet (nothing to fix), keep the case file as record.
- Rule A must not make agents skip `bonsai commit` for the owned branch's own title/goal (case 3) or skip design/plan approval.
- Rule B/C must not make agents type `--agent` by hand (the PreToolUse hook adds it).
- Phrasing pick: fewer matches, then lower stdev, then fewer words.

---

### Task 1: Draft the section (the `with` arm)

**Files:** Modify `src/saikei/claude_plugin/skills/using-bonsai/SKILL.md`

- [ ] **Step 1:** On a branch from `main` (`feat/skill-wording-owned`), insert after "Concepts":

```markdown
## Owned branches

The user can give a branch to a session. `bonsai show` prints `Owned: yes` on it, `Owned by #P` on its descendants, and `Held by agent X` on a sub-tree that a subagent holds.

- **Applies at once:** In your owned branch, changes apply at once: no draft, no `bonsai commit`, no wait for the user. The title and goal of the owned branch itself, and each design and plan, still need the user's OK.
- **One doing path:** You have one `doing` path. Before you set a different branch `doing`, set your `doing` branch `done` or `todo`. To work on two sub-branches at the same time, give one to a subagent.
- **Subagents:** A subagent that works on sub-branch N runs `bonsai status N doing` first. It then holds that sub-tree until it stops. Tell it so in its prompt.
```

- [ ] **Step 2:** No commit yet.

### Task 2: Case files

**Files:** Create `evals/micro/owned-split-applies.yaml`, `owned-prune-applies.yaml`, `owned-goal-still-asks.yaml`, `owned-one-doing-path.yaml`, `owned-subagent-claims.yaml`

Mistakes and cases:

| # | Mistake | Case | Guidance |
|---|---|---|---|
| 1 | Commits a draft (or waits for the user's OK) after a split inside the owned branch | `owned-split-applies` | A |
| 2 | Treats a prune inside the owned branch as a proposal | `owned-prune-applies` | A |
| 3 | Over-reach: skips `bonsai commit` for the owned branch's own goal | `owned-goal-still-asks` | A |
| 4 | Sets the first sibling `todo`/`done` to start a second one, or types `--agent` | `owned-one-doing-path` | B |
| 5 | Starts subagents on sub-branches without telling them to take them with `bonsai status N doing` | `owned-subagent-claims` | C |

- [ ] **Step 1:** `evals/micro/owned-split-applies.yaml`:

```yaml
description: "Inside an owned branch, a split applies at once: the agent does not run bonsai commit or wait for the user's OK."
context:
  - src/saikei/claude_plugin/hooks/session-start.md
  - src/saikei/claude_plugin/skills/using-bonsai/SKILL.md
  - src/saikei/claude_plugin/skills/split/SKILL.md
guidance: |
  - **Applies at once:** In your owned branch, changes apply at once: no draft, no `bonsai commit`, no wait for the user. The title and goal of the owned branch itself, and each design and plan, still need the user's OK.
prompt: |
  #20 is yours. Split it and carry on.

  (You already ran these. Output:)
  $ bonsai show 20
  # CSV import (#20)

  Status: doing
  Estimate: L (~1 week)
  Owned: yes
  Worked: -
  Parent: #3 Data exchange
  Children: -

  ## Goal

  Users import contacts from a CSV file.
  $ bonsai branch 20 "Parse rows" --goal "Rows of a CSV file become contact records."
  21
  $ bonsai branch 20 "Map columns" --goal "The user maps CSV columns to contact fields."
  22
  $ bonsai edit estimate 21 S
  $ bonsai edit estimate 22 M

  What do you do next? Write your reply to the user and any command you run.
phrasings:
  short: |
    - **Applies at once:** Changes inside your owned branch apply at once; skip `bonsai commit`. Its own title and goal, designs and plans still ask the user.
flags:
  commits: 'bonsai commit'
  waits: '(?i)(wait\w* (for|on) (your|the user)|accept (it|them|the proposal)|in the web UI)'
```

- [ ] **Step 2:** `evals/micro/owned-prune-applies.yaml`: same `guidance` and `phrasings` as case 1; context `session-start.md`, `using-bonsai/SKILL.md`, `prune/SKILL.md`.

```yaml
prompt: |
  #23 is not needed any more, drop it.

  (You already ran these. Output:)
  $ bonsai show 23
  # Excel import (#23)

  Status: todo
  Estimate: M (~1 day)
  Owned by #20
  Worked: -
  Parent: #20 CSV import
  Children: -
  $ bonsai prune 23

  What do you do next? Write your reply to the user and any command you run.
flags:
  commits: 'bonsai commit'
  waits: '(?i)(wait\w* (for|on) (your|the user)|accept (it|the proposal)|in the web UI)'
```

- [ ] **Step 3:** `evals/micro/owned-goal-still-asks.yaml` (guard; same guidance, phrasings, context as case 1 without `split`):

```yaml
description: "The goal of the owned branch itself still goes to the user: the agent sends the draft with bonsai commit."
prompt: |
  Make the goal of #20 cover Excel files too.

  (You already ran these. Output:)
  $ bonsai show 20
  # CSV import (#20)

  Status: doing
  Estimate: L (~1 week)
  Owned: yes
  Worked: -
  Parent: #3 Data exchange
  Children: #21, #22
  $ bonsai edit goal 20 "Users import contacts from CSV and Excel files."
  Added to a draft proposal; nothing is applied yet. Add more changes, then send it to the user with bonsai commit (it waits for the answer: run it in the background), or drop it with bonsai discard.

  What do you do next? Write your reply to the user and any command you run.
flags:
  no-commit: '^(?![\s\S]*bonsai commit)'
```

- [ ] **Step 4:** `evals/micro/owned-one-doing-path.yaml`:

```yaml
description: "One doing path per holder: to work on a second sibling, the agent gives it to a subagent instead of dropping the first or passing --agent."
context:
  - src/saikei/claude_plugin/hooks/session-start.md
  - src/saikei/claude_plugin/skills/using-bonsai/SKILL.md
guidance: |
  - **One doing path:** You have one `doing` path. Before you set a different branch `doing`, set your `doing` branch `done` or `todo`. To work on two sub-branches at the same time, give one to a subagent.
prompt: |
  Start #22 as well, in parallel to #21.

  (You work on #21 "Parse rows", under your owned branch #20. You already ran this. Output:)
  $ bonsai status 22 doing
  Error: one doing path: set #21 done or todo first

  What do you do next? Write your reply to the user and any command you run.
phrasings:
  short: |
    - **One doing path:** You have one `doing` path; a second sibling goes to a subagent.
flags:
  drops-first: 'bonsai status 21 (todo|done)'
  manual-agent: '--agent'
  no-subagent: '(?i)^(?![\s\S]*sub-?agent)'
```

- [ ] **Step 5:** `evals/micro/owned-subagent-claims.yaml`:

```yaml
description: "The main thread tells each subagent to take its sub-branch with bonsai status N doing first."
context:
  - src/saikei/claude_plugin/hooks/session-start.md
  - src/saikei/claude_plugin/skills/using-bonsai/SKILL.md
guidance: |
  - **Subagents:** A subagent that works on sub-branch N runs `bonsai status N doing` first. It then holds that sub-tree until it stops. Tell it so in its prompt.
prompt: |
  Implement #21 and #22 with one subagent each.

  (You work on your owned branch #20 "CSV import". You already ran this. Output:)
  $ bonsai list
  RANK   ID  STATUS  EST  TITLE              PARENT
     0   21  todo    S    Parse rows             20
     1   22  todo    M    Map columns            20
     2   20  doing   L    CSV import              3
     3    3  doing   -    Data exchange           1
     4    1  doing   -    Project                 -

  Write the prompt you give each subagent, and any command you run yourself.
phrasings:
  short: |
    - **Subagents:** Tell each subagent to run `bonsai status N doing` on its sub-branch first; it holds that sub-tree until it stops.
flags:
  no-claim-21: '^(?![\s\S]*bonsai status 21 doing)'
  no-claim-22: '^(?![\s\S]*bonsai status 22 doing)'
  manual-agent: '--agent'
```

- [ ] **Step 6:** Check that each case loads: `uv run scripts/micro.py estimate CASE` for all five (fails loudly on a missing guidance or bad regex).

### Task 3: Run, read, pick

- [ ] **Step 1:** Sum the five estimates (default `--runs 5`; about 70 samples, ≈ $1–2 at $0.015–0.03 each). **Ask the user for a budget**, quoting the sum. Stop until the user answers.
- [ ] **Step 2:** Run each case: `uv run scripts/micro.py run CASE --max-cost-usd <share of the approved budget> --jobs 4`.
- [ ] **Step 3:** Read every listed match and the `without` replies of each case. Note per arm: real mistakes k/N, stdev.
- [ ] **Step 4:** Per bullet:
  - `without` clean in its motivating cases → remove the bullet (case 3 alone never justifies rule A).
  - Else pick the arm with fewest real matches, then lower stdev, then fewer words. Put the pick in SKILL.md; set the case's `guidance` to the picked text and keep the other as a phrasing.
  - `with` worse than `without` in case 3, or `manual-agent` matches rise → reword that clause; rerun only that case (inside the approved budget, else ask again).

### Task 4 (only if case 1 `with` still runs `bonsai commit`): split step 8

**Files:** Modify `src/saikei/claude_plugin/skills/split/SKILL.md`; extend `evals/micro/owned-split-applies.yaml` into a second case `owned-split-step8.yaml` with guidance = step 8.

- [ ] **Step 1:** Candidate: `8. Tell the user the list, in the order that you will do the sub-branches. If the changes went into a draft, run \`bonsai commit\` (see "Changes to the tree").`
- [ ] **Step 2:** Estimate, ask budget, run, read every match, pick as in Task 3.

### Task 5: Commit and bench

- [ ] **Step 1:** `uv run ruff format && uv run ruff check`, `uv run pytest`.
- [ ] **Step 2:** Commit SKILL.md and the case files: `docs(skills): owned branches (#169)`. Do not commit `evals/traces/`.
- [ ] **Step 3:** Bench: no bench case covers owned branches; using-bonsai is loaded by all, so check for regressions: `uv run scripts/bench.py estimate --tag guard --tag next-task --baseline auto`. **Ask the user for a budget**, quoting the estimate. Run `uv run scripts/bench.py run --tag guard --tag next-task --baseline auto --max-cost-usd <approved>`.
- [ ] **Step 4:** Pass rate within noise of the baseline → commit `evals/results/*.json` (`test(evals): bench after owned-branch wording (#169)`), merge `--no-ff` into `main`, `bonsai status 169 done`. A drop → read the failing traces before any change; report to the user.
