# Subagent holds a sub-tree (#167) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A subagent of the owning session takes a sub-tree with `bonsai status N doing` and holds it until it stops; inside it the subagent changes the tree at once, and the main thread asks.

**Slice of:** `docs/superpowers/plans/2026-12-20-agent-owned-branch.md` Tasks 0 (done: spike), 1 (`agent_claim`), 3 (agent claims), 7 (hook). Spec: `docs/superpowers/specs/2026-12-20-agent-owned-branch-design.md` ("Doing path and handover", "Approaches: Subagent identity").

**Left to later branches:** tokens per agent path (#168), skill wording (#169).

## Global Constraints
- Holder = (`CLAUDE_CODE_SESSION_ID`, agent id from the global CLI option `--agent`, `None` for the main thread).
- `agent_claim` written with Core statements, outside the undo history. Migration 0027 changes no `branch` rows.
- Refusal text for a branch inside a live claim: `#N is held by subagent <agent_id> until it stops`.
- `bonsai show` line on a claimed branch: `Held by agent <agent_id>`.
- No code comments. Conventional Commits. `uv run ruff format && uv run ruff check`, `uv run pyright`, `uv run pytest` before each commit.

## Decisions beyond the spec
- The hook rewrites `bonsai ` at each command position (start, after `&&`, `||`, `;`, `|`), not an env export: the spike showed the permission check runs on the rewritten command, and only a command still starting with `bonsai` matches `Bash(bonsai:*)`.
- `--agent` is a hidden global option: it is for the hook, not for people.
- A subagent's claimed branch keeps the owned branch's rule: its own title and goal are free for the subagent only if the main thread could change them (the root of `covers` stays the owned branch).
- A subagent may claim only once per lifetime: a second `doing` outside its claim is `PathConflictError` on its own path.

## Review Focus
- Main thread sets doing on a branch inside a live claim: refused with the held text, nothing changes (today it would hit `SessionBusyError`).
- Main thread's current branch was inside the newly claimed sub-tree: its current falls back to the nearest doing ancestor in its scope.
- A second subagent claims inside or above a live claim: refused; nothing changes.
- SubagentStop for an agent that never claimed: no error, nothing changes.
- User clears `owned` while a claim is live: the claim ends; the subagent's next change drafts.

---

### Task 1: Schema

**Files:** Modify `src/saikei/models.py`; Create `src/saikei/migrations/versions/0027_agent_claim.py`; Test `tests/test_db.py`

**Interfaces:**
- `AgentClaim(id, session_id: str, agent_id: str, branch_id: int (FK branch.id), started_at: datetime, ended_at: datetime | None)`, table `agent_claim`, autoincrement, index (`session_id`, `agent_id`).

- [ ] **Step 1:** Test `test_migration_0027_adds_agent_claim`: a 0026 database upgrades; `agent_claim` exists and is empty; `branch` and `change` rows unchanged.
- [ ] **Step 2:** FAIL. **Step 3:** Model, migration (AGENTS.md command, rev 0027, cleaned up). **Step 4:** Pass.
- [ ] **Step 5:** Commit `feat(db): agent claims (#167)`.

### Task 2: Agent claims in `ownership` and `set_status`

**Files:** Modify `src/saikei/ownership.py`, `src/saikei/core.py`; Test `tests/test_ownership.py`, `tests/test_core.py`

**Interfaces:**
- `ownership.scope(session, session_id, agent_id: str | None = None) -> frozenset[int]`: main thread: as today minus subtrees of live claims of the session; agent: subtree of its live claim, else empty.
- `ownership.current(session, session_id, agent_id=None) -> int | None`: as today, per holder; an agent's fallback root is its claimed branch; `None` without a live claim.
- `ownership.take_path(session, session_id, branch_id, agent_id=None) -> bool`: agent without a live claim and `branch_id` in the main-thread scope: inserts `agent_claim` and a `path_change` (agent), returns True. Agent with a claim: as today within its scope.
- `ownership.held_by(session, branch_id) -> str | None`: agent id of the live claim covering the branch.
- `ownership.end_agent(session, session_id, agent_id) -> None`: sets `ended_at` on its live claim; no-op without one.
- `ownership.HeldByAgentError(branch_id, agent_id)`, text from Global Constraints.
- `core.set_status(..., session_id=None, agent_id=None)`: doing by a holder on a branch held by another holder's claim → `HeldByAgentError`; agent doing → `take_path` with the agent; never a session claim for an agent.

- [ ] **Step 1:** Tests (owned #2 held by S; #4, #5 children; #6 under #4):
  - `test_agent_claims_subtree`: `set_status(4, doing, session_id=S, agent_id="a")` → claim row for #4; `scope(S) == {2,5}`; `scope(S,"a") == {4,6}`; `current(S,"a") == 4`; `#4.session_id is None`.
  - `test_main_thread_refused_inside_claim`: then `set_status(6, doing, session_id=S)` raises `HeldByAgentError`, text `#6 is held by subagent a until it stops`.
  - `test_second_agent_refused`: agent "b" doing #6 → `HeldByAgentError`; doing #2's other child #5 works.
  - `test_agent_second_claim_conflicts`: agent "a" doing #5 → `PathConflictError`.
  - `test_main_current_stays_above_claim`: S doing #4; agent "a" doing #6 → claim #6; `current(S) == 4`.
  - `test_main_current_falls_back_when_claimed`: S doing #4; agent "a" doing #4 → claim #4; `current(S) == 2`.
  - `test_end_agent_returns_subtree`: `end_agent(S,"a")` → `scope(S) == {2,4,5,6}`; second call no-op.
  - `test_agent_without_owned_branch`: session T holds no owned branch; `set_status(4, doing, session_id=T, agent_id="a")` → no claim row, today's session claim of #4 by T.
- [ ] **Step 2:** FAIL. **Step 3:** Implement. **Step 4:** Pass plus full `tests/test_core.py`, `tests/test_ownership.py`.
- [ ] **Step 5:** Commit `feat(core): a subagent holds a sub-tree of an owned branch (#167)`.

### Task 3: Agent changes apply at once; CLI `--agent`; show line

**Files:** Modify `src/saikei/proposals.py`, `src/saikei/cli.py`, `src/saikei/core.py` (details for show), `src/saikei/core.py` `set_owned`; Test `tests/test_proposals.py`, `tests/test_cli.py`, `tests/test_core.py`

**Interfaces:**
- `proposals.draft_if_needed(engine, step, session_id=None, agent_id=None)`; `_apply_owned(engine, step, session_id, agent_id)`: root = `owned_root` of the session; scope = holder's scope.
- CLI: `main` gets hidden option `--agent TEXT` stored on `click.Context.obj`; helper `_holder() -> tuple[str | None, str | None]`; `_draft` and `status` pass both. `set_status` steps carry `agent_id` when set.
- `bonsai show`: `Held by agent <id>` from `ownership.held_by`.
- `core.set_owned(..., False)`: ends live claims in the subtree.

- [ ] **Step 1:** Tests:
  - `test_agent_create_inside_claim_applies`: agent "a" holds #4; `create_branch(parent 4)` with holder (S,"a") → `Applied`.
  - `test_agent_create_outside_claim_asks`: same agent, parent #5 → drafted.
  - `test_main_thread_inside_claim_asks`: holder (S, None), prune #6 → drafted.
  - `test_cli_agent_option`: `bonsai --agent=a status 4 doing` with `CLAUDE_CODE_SESSION_ID=S` → claim row; `bonsai show 4` has `Held by agent a`.
  - `test_clear_owned_ends_claims`: `set_owned(2, False)` → claim `ended_at` set.
- [ ] **Step 2:** FAIL. **Step 3:** Implement. **Step 4:** Pass.
- [ ] **Step 5:** Commit `feat(cli): subagent changes inside its sub-tree apply at once (#167)`.

### Task 4: Hooks: pass the agent id, end the claim

**Files:** Modify `src/saikei/cli.py`, `src/saikei/claude_plugin/hooks/hooks.json`, `src/saikei/core.py` (`record_agent` or a new `end_agent` wrapper); Test `tests/test_cli.py`, `tests/test_plugin.py`

**Interfaces:**
- `bonsai hook pre-tool`: input with `agent_id`, `tool_name == "Bash"`: replace regex `(^|&&|\|\||;|\|)(\s*)bonsai(?=\s|$)` with `\1\2bonsai --agent=<agent_id>`; if changed, print `{"hookSpecificOutput": {"hookEventName": "PreToolUse", "updatedInput": {...tool_input, "command": new}}}`; else nothing. Never `permissionDecision`.
- `hooks.json`: `PreToolUse` with matcher `Bash`, command `command -v bonsai >/dev/null 2>&1 && bonsai hook pre-tool || true`.
- `bonsai hook subagent-stop`: after recording tokens, `core.end_agent(engine, session_id, agent_id)` (also when the transcript is missing).

- [ ] **Step 1:** Tests: `test_pre_tool_rewrites_bonsai` (`"bonsai status 4 doing"` → `"bonsai --agent=a status 4 doing"`), `test_pre_tool_rewrites_each_command` (`"cd x && bonsai show 4; bonsai list"`), `test_pre_tool_main_thread_silent`, `test_pre_tool_other_commands_silent` (`"echo bonsai"` → no output), `test_hooks_json_pre_tool`, `test_subagent_stop_ends_claim`.
- [ ] **Step 2:** FAIL. **Step 3:** Implement. **Step 4:** Pass; full `uv run pytest`, ruff, pyright.
- [ ] **Step 5:** Commit `feat(plugin): tell bonsai which subagent calls it (#167)`.

### Task 5: Live check
- [ ] Headless `claude -p` in a scratch copy of a project with an owned branch: a subagent runs `bonsai status N doing`, then `bonsai show N` shows `Held by agent …`; after it stops, the line is gone. Read the result; no commit.
