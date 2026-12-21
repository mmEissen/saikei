# Agent-owned branch (#155)

## Why
#150: an agent works a branch end to end and stops only for design and plan approval. Today every structural change under the branch (add, prune, sort, retitle a sub-branch, replace details) goes through a draft proposal the user must accept, and a session can hold only one branch, so the agent stalls on each change and cannot take up sub-branches.

## Goals
- The user marks a branch as owned. The session of that branch owns the branch and all its descendants.
- Inside its scope the owner changes the tree at once, with no draft and no confirmation; sets descendants doing; attaches and waits for design docs and plans of descendants.
- The owner hands a sub-tree to one of its subagents for the subagent's lifetime.
- Tokens and time go to the deepest doing branch of whoever spent them; the totals including sub-branches stay as today.
- Design and plan approval stay with the user.

## Non-goals
- The agent marking a branch owned itself.
- Spawning sessions for child branches: the coding agent's subagents cover that. Whether the owner works on children itself or through subagents stays open.
- Changes to `doing`/`done` status rules for non-owned branches.

## Anti-goals
- An owned change that reorders, retitles or otherwise changes anything outside the scope without the user's OK.
- Two holders (main thread, subagents) changing the same sub-tree.

## Terms
- **Holder:** a session's main thread (`agent_id` none) or one of its subagents (`agent_id` from Claude Code). Every hook input from inside a subagent carries `agent_id`; the main thread has none.
- **Scope of a holder:** main thread: the owned branch and its descendants, minus sub-trees held by its live subagents. Subagent: the sub-tree it claimed.
- **Current branch of a holder:** the deepest branch on its doing path; it gets the holder's tokens and time.

## Ownership
- New column `branch.owned` (bool, default false). Only the web UI sets or clears it: a toggle in the branch panel, a badge in the tree. It stays after done and after prune/restore.
- The owner is the session linked to the branch (`branch.session_id`); without one, the next session that links or claims it (#152, #156).
- Marking owned replaces descendant sessions: every descendant's `session_id` is cleared, and each replaced session gets a note on its next prompt: `#X now belongs to the session of #P; stop work on it.` Their recorded time stays where it is.
- Clearing `owned`: subagent claims under it end; the owner keeps its own branch; changes below ask again.
- `bonsai show`: `Owned: yes` on the owned branch, `Owned by #P` on a descendant, `Held by agent <id>` on a branch a subagent claimed.

## Owned changes
- A change is owned when the calling holder's scope covers it:
  - `create_branch`: parent in scope.
  - `prune_branch`, `restore_branch`: branch in scope (restore: target parent in scope); not the owned branch itself.
  - `edit_title`, `edit_goal`: a descendant (the owned branch's own title and goal still ask).
  - `edit_details` (replace), `edit_estimate`: branch in scope, owned branch included.
  - `set_status` to `todo`: a descendant.
  - `move_branch`, `reparent_branch`: branch and target (or new parent) in scope.
- An owned change applies at once only if, replayed on the tree, it changes nothing outside the scope:
  - every branch outside keeps its fields (parent, title, goal, details, status, estimate, pruned);
  - the branches outside keep their order among themselves;
  - every in-scope branch that exists before and after keeps the same set of outside branches ranked above it.
  Rank numbers may shift (create renumbers). If the check fails, the change goes to the draft as today.
- An owned change that needs a confirmation token (prune, side-effect moves) takes the token of the current tree and applies.
- Owned changes apply also while a draft is open or a proposal waits; they do not join the draft. A waiting proposal whose tree changed ends with the existing "Not applied: the tree changed"; a draft that no longer replays gives the existing `DraftBrokenError`.
- Owned changes record as agent changes: the user can undo them in the history.
- A holder changing a branch in another holder's scope (main thread inside a live subagent's sub-tree, or the reverse) gets the normal ask-first path.

## Doing path and handover
- The CLI learns the holder: a PreToolUse hook on Bash, when its input has `agent_id`, rewrites each `bonsai ` at a command position to `bonsai --agent=<agent_id> `. The CLI reads `--agent` next to `CLAUDE_CODE_SESSION_ID`.
- `bonsai status N doing` by a holder with N in its scope:
  - N must be the current branch's descendant, or the current branch itself; otherwise refused: `one doing path: set #C done or todo first`. Branches between the current branch and N become doing as today.
  - N becomes the holder's current branch. No session claim: the session still holds one branch.
- `bonsai status N doing` by a subagent with N in its session's main-thread scope and not held by another subagent: the subagent claims the sub-tree of N. It leaves the main thread's scope; if the main thread's current branch was inside it, the main thread's current branch becomes the deepest doing ancestor of N in its scope.
- `bonsai status C done` (or `todo`) on a holder's current branch: its parent becomes current, if in scope; for a subagent setting its claimed branch done, the claim stays until it stops.
- SubagentStop ends the subagent's claim: the sub-tree returns to the main thread. Statuses stay as the subagent left them.
- New tables, outside the undo history (like `work_span`):
  - `agent_claim(session_id, agent_id, branch_id, started_at, ended_at)`.
  - `path_change(session_id, agent_id, branch_id, at)`: every change of a holder's current branch.

## Tokens and time
- Main thread: spans split when its current branch changes (the split on claim exists; it now follows `path_change`). `spans._target` reads the current branch instead of `branch.session_id`.
- Subagent: at SubagentStop, `spans.record_agent` splits the transcript by message timestamp against the agent's `path_change` rows and credits each message to the branch current at that time. Messages before the first `path_change` go to the main thread's current branch at that time.
- Totals including sub-branches: unchanged (`spans._subtree`).

## Design docs and plans of descendants
- `bonsai design`/`plan` already accept any branch.
- `bonsai await-branch N` accepts any branch in the holder's scope (today only the session's own branch, `notes.NotSessionBranchError`). The cursor and waiting marker stay the session's; the events waited for are N's.
- The user's changes reach the owner through the existing change notes (#152) for every descendant, not only children.

## Skills
- `using-bonsai`: on an owned branch, changes inside it apply at once; one doing path per holder; a subagent takes a sub-branch with `bonsai status N doing`.
- Micro-test each line first (AGENTS.md), budget asked from the user.

## Approaches
Owned changes:
- **A (picked): scope rule plus a replay check in `proposals.draft_if_needed`.** One place decides; the replay already runs; the outside-unchanged check covers every operation, including side effects.
- B: per-operation rules in `core`. Spreads ownership over every core function.
- C: owned changes still draft but auto-accept. Undo history, pending-proposal refusal and UI flicker stay in the way.

Subagent identity:
- **A (picked): hook passes `agent_id` to the `bonsai` command.** The CLI parses its own arguments; no prompt convention. Spike (2026-12-21, #167): the PreToolUse input of a subagent's Bash call carries `agent_id`; the permission check runs on the rewritten command, so `export BONSAI_AGENT_ID=…; bonsai …` was refused under the allow rule `Bash(bonsai:*)`, while `bonsai --agent=… …` ran.
- B: PostToolUse hook parses `bonsai status N doing` out of the command text. Breaks on `cd … &&`, variables.
- C: first prompt line `Branch #ID`. Relies on the agent's wording.
- D: parent passes `--agent=<id>`. A synchronous subagent's id is unknown to the main thread until it ends.

Subagent tokens:
- **A (picked): split the transcript by timestamp against `path_change`.** Same rule as the main thread.
- B: credit at each `bonsai` call. Coarser, still needs the history.

## Left to the builder
- Toggle and badge look (follow the doing/estimate styles).
- The exact form of the outside-unchanged check (compare rows inside the replay savepoint).
- Migration number and whether `path_change` and `agent_claim` share a table.
