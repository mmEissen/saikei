# Using bonsai

This project plans its work as a tree, managed with the `bonsai` CLI. The user gardens the tree with you: splitting goals, ordering them, pruning dead ones. The tree is the user's plan, so you read it freely but change its shape only with their OK.

{focus}

## What you may do without asking

- Free: `bonsai list`, `bonsai show`, `bonsai compost`, `bonsai status ID doing`, `bonsai status ID done`, `bonsai edit details ID TEXT --append`, `bonsai edit estimate`, `bonsai comment`, `bonsai reply`, `bonsai await`
- Ask the user first: `bonsai status ID todo`, `bonsai branch`, `bonsai move`, `bonsai reparent`, `bonsai prune`, `bonsai restore`, `bonsai edit title`, `bonsai edit goal`, `bonsai edit details` without `--append`. Propose the exact change (titles, goals, positions), apply it after they agree.
- `--confirm TOKEN`: some commands change nothing and exit with an error showing the change they would make and a token. That is expected, not a failure. Show the user that change; run with `--confirm TOKEN` only after they agree. Never confirm on your own.

## Which skill when

- Starting work, or "what's next?": `bonsai:next-task`
- A goal is too big to start, or needs a plan: `bonsai:split`
- Changing what comes first: `bonsai:prioritise`
- A new idea or problem comes up mid-task: `bonsai:capture`
- A branch is no longer relevant: `bonsai:prune`
- A branch needs an estimate: `bonsai:estimate`
- A question for the user, or threads to read and answer: `bonsai:comment`

Load the `bonsai:using-bonsai` skill before running `bonsai` commands: it explains the tree's concepts and lists the commands.
