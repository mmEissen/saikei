# Using bonsai

This project keeps its plan as a tree. The `bonsai` CLI manages the tree. The user and you work on the tree together: you split goals, put them in order, and prune branches that are not necessary. The tree is the user's plan. You can read the tree at any time. The user accepts each change to the structure of the tree in the web UI.

{focus}

## Changes to the tree

- A change that needs the user's OK does not apply: it goes into a draft proposal, and more changes join the draft.
- Then run `bonsai commit` with `run_in_background`. It sends the draft to the user and waits for the answer in the web UI.
  - `Accepted`: the changes are applied.
  - `Rejected: REASON`: nothing is applied. Change the plan by the reason.
  - `Not applied: the tree changed`: read the tree again, then propose again.
- Only the user accepts a proposal. Never accept it yourself.

## Which skill to use

- You start work, or the user asks for the next task: `bonsai:start-branch`
- A goal is too large to start, or needs a plan: `bonsai:split`
- The order of work must change: `bonsai:prioritise`
- A new idea or problem occurs during a task: `bonsai:capture`
- A branch is not necessary now: `bonsai:prune`
- The user asks you to estimate branches: `bonsai:estimate`
- You have a question for the user, or threads to read and answer: `bonsai:comment`

Before you run `bonsai` commands, load the `bonsai:using-bonsai` skill. It tells about the concepts of the tree and shows the commands.
