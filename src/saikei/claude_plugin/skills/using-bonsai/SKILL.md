---
name: using-bonsai
description: Use in a project that has a `.bonsai/` folder, before you run `bonsai` commands.
---

# Using bonsai

## Concepts

- **Trunk:** The root of the tree. It is the project and its goal.
- **Branch:** A node with a goal that gives a result. The branch helps to complete the goal of its parent.
- **Goal and details:** The goal is one line. It tells why the branch is necessary. The details contain context, decisions, and links to files (paths from the repository root), in markdown.
- **Status:** `todo`, `doing`, or `done`. Each session works on one `doing` branch; its ancestors are also `doing`. A branch can be `done` only when all its descendants are `done`.
- **Estimate:** The size of the work, from XS to XL. `-` means no estimate. Load `bonsai:estimate` only when the user asks you to estimate branches.
- **Priority:** Each branch is in a row. A higher row has a higher priority. `bonsai list` shows the row as RANK. 0 is the highest.
  - A child is always above its parent.
  - Done branches do not move.
- **Pruned:** A pruned branch is in the compost. You can restore it. Before you prune or restore a branch, load `bonsai:prune`.
- **Threads:** Conversations between you and the user. Before you start or answer a thread, load `bonsai:comment`.

## Owned branches

The user can give a branch to a session. `bonsai show` prints `Owned: yes` on it, `Owned by #P` on its descendants, and `Held by agent X` on a sub-tree that a subagent holds.

- **Applies at once:** Changes inside your owned branch apply at once; skip `bonsai commit`. Its own title and goal, designs and plans still ask the user.
- **Subagents:** Tell each subagent to run `bonsai status N doing` on its sub-branch first; it holds that sub-tree until it stops.

## Commands

```
bonsai list [--all]                       # todo and doing branches, by priority (--all adds done branches)
bonsai show ID                            # one branch as markdown: status, parent, children, goal, details, threads
bonsai status ID todo|doing|done
bonsai branch PARENT_ID TITLE [--goal TEXT]   # shows the new ID
bonsai move ID --above|--below OTHER
bonsai reparent ID PARENT                 # moves the branch directly above PARENT
bonsai edit title ID TEXT
bonsai edit goal ID TEXT
bonsai edit details ID TEXT [--append]   # --append adds the text after an empty line
bonsai edit estimate ID XS|S|M|L|XL|-     # - removes the estimate
bonsai prune ID
bonsai compost                            # pruned branches, newest first; sub-branches have an indent
bonsai restore ID PARENT                  # moves the branch from the compost to directly above PARENT
bonsai commit                             # send the draft proposal to the user, wait for the answer (run in the background)
bonsai discard                            # drop the draft proposal
bonsai ui                                 # web UI for the user; prints its URL
```
