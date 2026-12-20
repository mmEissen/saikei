# Agent-owned branch (#155)

## Why
#150: an agent works a branch end to end and stops only for design and plan approval. Today every structural change under the branch (add, prune, sort, retitle a sub-branch, replace details) goes through a draft proposal the user must accept, so the agent stalls on each one.

## Goals
- The user marks a branch as owned. Inside its scope the agent's changes apply at once, with no draft and no confirmation.
- Scope: the owned branch and all its descendants.
- Design and plan approval stay as today.

## Non-goals
- The agent marking a branch owned itself.
- Binding ownership to one session: any agent's change inside the scope counts.
- Changes to `doing`/`done` status rules (already applied directly).

## Anti-goals
- An owned change that reorders, retitles or otherwise changes anything outside the scope without the user's OK.

## Rules
- New column `branch.owned` (bool, default false), migration 0025. Only the web UI sets or clears it; no CLI command. It stays after done and after prune/restore.
- A change is *owned* when the scope of an owned branch covers it:
  - `create_branch`: parent in scope.
  - `prune_branch`, `restore_branch`: branch in scope (restore: target parent in scope); not the owned branch itself.
  - `edit_title`, `edit_goal`: a descendant of the owned branch (the owned branch's own title and goal still ask).
  - `edit_details` (replace), `edit_estimate`: branch in scope, owned branch included.
  - `set_status` to `todo`: a descendant.
  - `move_branch`, `reparent_branch`: branch and target (or new parent) in scope.
- An owned change applies at once only if, replayed on the tree, it changes nothing outside the scope:
  - every branch outside keeps its fields (parent, title, goal, details, status, estimate, pruned);
  - the branches outside keep their order among themselves;
  - every in-scope branch that exists before and after keeps the same set of outside branches ranked above it.
  Rank numbers may shift (create renumbers). If the check fails, the change goes to the draft as today.
- An owned change that needs a confirmation token (prune, side-effect moves) takes the token of the current tree, like a proposal check does, and applies.
- Owned changes apply also while a draft is open or a proposal waits. They do not join the draft. A waiting proposal whose tree changed ends with the existing "Not applied: the tree changed". A draft that no longer replays gives the existing `DraftBrokenError` on the next change or commit.
- Owned changes record as agent changes: the user can undo them in the history.

## UI and CLI
- Branch panel: an "Agent owns this branch" toggle. Tree: a small badge on owned branches.
- `bonsai show`: a line `Owned: yes` when set, and `Owned by #ID` for a descendant, so the agent knows.
- Commands print what they print when a change applies directly today.

## Skills
- `using-bonsai`, "Changes to the tree": one line that on an owned branch, changes inside it apply at once. Micro-test first (AGENTS.md), budget asked from the user.

## Approaches
- **A (picked): scope rule plus a replay check in `proposals.draft_if_needed`.** One place decides; the replay already runs; the outside-unchanged check covers every operation, including side effects, without per-operation rank logic.
- B: per-operation rules in `core` (e.g. a move clamps at the scope edge). Spreads ownership across every core function and duplicates what the replay shows.
- C: owned changes still draft but auto-accept. Keeps one path, but the undo history, pending-proposal refusal and the UI flicker of a proposal stay in the way.

## Left to the builder
- Where the toggle sits in the panel and how the badge looks (follow the doing/estimate styles).
- The exact form of the outside-unchanged check (compare before/after rows inside the replay savepoint).
