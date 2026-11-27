# Using bonsai

This project keeps its plan as a tree. The `bonsai` CLI manages the tree. The user and you work on the tree together: you split goals, put them in order, and prune branches that are not necessary. The tree is the user's plan. You can read the tree at any time. Change the structure of the tree only when the user agrees.

{focus}

## What you can do without asking

- You can use these commands at any time: `bonsai list`, `bonsai show`, `bonsai compost`, `bonsai status ID doing`, `bonsai status ID done`, `bonsai edit details ID TEXT --append`, `bonsai edit estimate`, `bonsai comment`, `bonsai reply`, `bonsai await`
- Ask the user before you use these commands: `bonsai status ID todo`, `bonsai branch`, `bonsai move`, `bonsai reparent`, `bonsai prune`, `bonsai restore`, `bonsai edit title`, `bonsai edit goal`, `bonsai edit details` without `--append`. Tell the user the exact change (titles, goals, positions). Do the change after the user agrees.
- `--confirm TOKEN`: Some commands do not make a change. They stop with an error that shows the change and a token. This is correct, not a failure. Show the change to the user. Run the command with `--confirm TOKEN` only after the user agrees. Do not confirm without the user.

## Which skill to use

- You start work, or the user asks for the next task: `bonsai:next-task`
- A goal is too large to start, or needs a plan: `bonsai:split`
- The order of work must change: `bonsai:prioritise`
- A new idea or problem occurs during a task: `bonsai:capture`
- A branch is not necessary now: `bonsai:prune`
- The user asks you to estimate branches: `bonsai:estimate`
- You have a question for the user, or threads to read and answer: `bonsai:comment`

Before you run `bonsai` commands, load the `bonsai:using-bonsai` skill. It tells about the concepts of the tree and shows the commands.
