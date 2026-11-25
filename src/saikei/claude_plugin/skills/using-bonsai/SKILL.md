---
name: using-bonsai
description: Use in any project with a `.bonsai/` folder - explains the bonsai project tree, the `bonsai` CLI, what you may change without asking, and which bonsai skill to use when.
---

# Using bonsai

This project plans its work as a tree, managed with the `bonsai` CLI. The
user gardens the tree with you: splitting goals, ordering them, pruning dead
ones. The tree is the user's plan, so you read it freely but change its shape
only with their OK.

## Concepts

- **Trunk:** the root, the project as a whole and its goal.
- **Branch:** a node with one deliverable goal that contributes to its
  parent's goal. Leaves are the actual work items.
- **Goal and details:** the goal says why, in a line or two. Details hold
  context, decisions and links to documents (repo-relative paths such as
  `docs/superpowers/specs/…`), as markdown.
- **Status:** `todo`, `doing`, `done`. Only one subtree is doing (the focus),
  plus the path from it up to the trunk. A branch can only be done when all
  its sub-branches are done.
- **Estimate:** how long one engineer would take to complete the branch,
  doing all of it (code, tests, migration, UI, docs, review); not how long
  you would take. Between two sizes, pick the closer one.

  | Size | Engineer time |
  |------|---------------|
  | XS   | ≪ 1 hour      |
  | S    | ~ 1 hour      |
  | M    | ~ 1 day       |
  | L    | ~ 1 week      |
  | XL   | ≫ 1 week      |

  XL is too big to start: split it first. Branches without an estimate show
  `-`; sizes don't add up, so a parent has its own estimate (or none).
- **Worked:** agent time, output tokens (effort) and API-equivalent cost on the
  branch and its sub-branches, measured by the plugin's hooks (prompt to end of
  turn while the branch is the focus; a running turn is updated after each tool
  call). Shown in `bonsai show`. It is agent work, so compare it
  to estimates as a ratio across branches, not one by one.
- **Priority** is a row: higher row = higher priority. `bonsai list` shows it
  as RANK, 0 is highest.
  - A child always ranks above its parent.
  - Done branches never move; their order records the order work was done.
  - Equal rank (a tie) means "order not decided yet".
  - Refine just in time: only the next-up branch gets split into detail;
    future work stays coarse.
- **Pruned** branches leave the tree, with their sub-branches, for the
  compost. Only to-do work goes there: a branch with a done branch at or
  below it cannot be pruned, and doing branches go back to to-do. A branch
  in the compost (an entry or one inside it) can be restored under a parent.
- **Threads:** a branch holds threads of comments by you and the user, in
  markdown: questions, answers, notes. They are a conversation, not part of
  the plan: undo never touches them and they cannot be edited or deleted.
  When a decision is the user's, ask in a thread on the branch and keep
  working on what does not depend on it; read replies with `bonsai show`
  (the user may also start threads for you). When you need the answer to go
  on, run `bonsai await THREAD` in the background (`run_in_background`: it
  blocks without timeout and foreground Bash times out after 10 minutes); it
  prints the reply when the user answers, and the user sees a dot on the
  branch while it runs.

## Commands

```
bonsai list [--all]                       # to-do and doing by priority (--all adds done)
bonsai show ID                            # one branch as markdown: status, parent, children, goal, details, threads
bonsai status ID todo|doing|done [--confirm TOKEN]
bonsai branch PARENT_ID TITLE [--goal TEXT]   # prints the new id
bonsai move ID --above|--below|--tie OTHER
bonsai reparent ID PARENT [--confirm TOKEN]   # moves directly above PARENT
bonsai edit title ID TEXT
bonsai edit goal ID TEXT
bonsai edit details ID TEXT [--append]   # --append adds after a blank line
bonsai edit estimate ID XS|S|M|L|XL|-     # - clears
bonsai comment ID TEXT                    # start a thread on branch ID; prints the thread id
bonsai reply THREAD TEXT                  # add a comment to a thread
bonsai await THREAD                       # wait for the user's reply on a thread and print it
bonsai prune ID [--confirm TOKEN]
bonsai compost                            # pruned branches, newest first, sub-branches indented
bonsai restore ID PARENT                  # back from the compost, directly above PARENT
bonsai undo [--confirm TOKEN]             # take back the newest change, yours or the user's
bonsai redo [--confirm TOKEN]
bonsai ui                                 # web UI for the user, http://127.0.0.1:8765
```

## What you may do without asking

- Free: `bonsai list`, `bonsai show`, `bonsai compost`, `bonsai status ID doing`,
  `bonsai status ID done`, `bonsai edit details ID TEXT --append`, `bonsai edit estimate`, `bonsai comment`, `bonsai reply`, `bonsai await`, and `bonsai undo` / `bonsai redo` of your own
  changes.
- Ask the user first: `bonsai status ID todo`, `bonsai branch`,
  `bonsai move`, `bonsai reparent`, `bonsai prune`, `bonsai restore`, `bonsai edit title`, `bonsai edit goal`,
  `bonsai edit details` without `--append`,
  and `bonsai undo` / `bonsai redo` of a change the user made (the command
  asks for a token then).
  Propose the exact change (titles, goals, positions), apply it after they
  agree.
- `--confirm TOKEN`: some commands change nothing and exit with an error
  showing the change they would make and a token. That is expected, not a
  failure. Show the user that change; run with `--confirm TOKEN` only after
  they agree. Never confirm on your own.

## Which skill when

- Starting work, or "what's next?": `bonsai:next-task`
- A goal is too big to start, or needs a plan: `bonsai:split`
- Changing what comes first: `bonsai:prioritise`
- A new idea or problem comes up mid-task: `bonsai:capture`
- A branch is no longer relevant: `bonsai:prune`
