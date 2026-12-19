# Design and plan approval (#153)

## Why
An agent that works a branch end to end (#150 AI ownership) stops only for design and plan approval. Today it asks in the chat; the branch does not show which design or plan belongs to it, and an agent waiting in the chat is woken only when the user types.

## Rules
- A branch has up to two documents: a design and a plan. Each is a repo path and a state: `waiting`, `approved`, `changes`. The plan also has a build mode once approved: `inline` or `subagents`.
- `bonsai design ID PATH` and `bonsai plan ID PATH` attach a document and set it to `waiting`. Attaching again (a new path, or the same path after `changes`) sets it to `waiting` again. Attaching needs no OK from the user (like `edit details --append`). A path that is not a file in the repo is an error.
- The flow: design → `waiting` → approved → plan → `waiting` → approved → build in the chosen mode. A plan cannot be attached while the design is not approved, if the branch has a design. A small change shown whole in the chat has no design and no plan (as brainstorming does today).
- The flow applies to every branch an agent starts (start-branch), not only to owned branches (#155). (My call; thread #19 open.)
- Approval decisions are the user's changes to the branch: they go into the undo history and `notes.note` reports them (`design approved`, `plan approved: subagents`, `design: changes requested`).
- Request changes takes a reason. The reason becomes the user's comment in a new thread on the branch, so the existing thread and note machinery carries it.

## UI (branch panel)
Under Goal, one row per attached document:

```
Design  docs/superpowers/specs/…-design.md   waiting   [Approve] [Request changes]
Plan    docs/superpowers/plans/….md          waiting   [Build inline] [Build with subagents] [Request changes]
```

- The path is a link; a click opens the file in VS Code (the existing `/open`).
- Approved rows show `approved` (plan: `approved · subagents`) and no buttons.
- Request changes opens a reason field; sending it sets `changes` and starts the thread.
- A branch with a `waiting` document shows the waiting dot in the tree, as an awaited thread does.
- Read-only while a proposal waits (`locked`), like the other fields.

## Reaching the agent
An event is an approval decision or the user's new comment on the branch. The agent learns of it in one of three states:

| Agent state | How it learns |
|---|---|
| Waiting | `bonsai await-branch ID` (run in the background) returns on the next event and prints the note line |
| Mid-turn | a new synchronous PostToolUse hook adds the note line to the agent's context |
| Idle | the existing note at the next prompt |

- The skill makes the agent run `bonsai await-branch` whenever it needs the user, so idle-while-needed is an agent mistake.
- `await-branch` uses the same cursor as the hooks (`notes`), so an event is reported once. While it waits, the branch shows the waiting dot; it records its pid like `bonsai await` does.
- No headless message to an idle session: the spike showed `claude -p --resume` turns appear in the VS Code panel only after a reload, and a headless turn has every permission refused.

## Agent instructions
- start-branch: after brainstorming writes the design doc, `bonsai design ID PATH`, then `bonsai await-branch ID`; on `changes` read the thread, revise, attach again. Same for the plan. Build inline or with subagents as approved.
- using-bonsai lists the new commands. The brainstorming skill's "ask for approval in the chat" is replaced by the UI approval for bonsai branches.
- Each wording change gets a micro-test first (AGENTS.md), within a budget the user gives.

## Approaches
- **A (picked): document fields on the branch, approval in the panel, events via notes.** Links stay visible on the branch; one wait command covers approvals and comments; reuses notes, threads, `/open`, undo.
- B: approval as a proposal operation. Proposals are tree changes the agent asks for; an approval is the user's decision on a file, and a proposal blocks other tree changes while it waits.
- C: threads only (agent posts the link, user replies "approved"). No code, but no button, no persistent link, no build-mode choice.
- Idle sessions woken by a headless `claude -p --resume`: dropped after the spike (see above).

## Builder notes
- New columns on `branch` (migration `0002`-style): `design_path`, `design_state`, `plan_path`, `plan_state`, `plan_build`. Add the state columns to `notes.FIELDS`, with the readable texts above instead of the bare field name.
- The synchronous PostToolUse hook starts a Python process per tool call; keep it to one cursor read. The existing async `progress` hook stays.
- `await-branch` and `await` (threads) overlap; merging them is out of scope.

## Non-goals
Ownership rights (#155). Waking idle sessions. Approving from the CLI.
