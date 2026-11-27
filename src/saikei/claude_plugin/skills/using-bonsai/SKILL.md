---
name: using-bonsai
description: Use in any project with a `.bonsai/` folder before running `bonsai` commands - explains the bonsai project tree and lists the `bonsai` CLI commands.
---

# Using bonsai

## Concepts

- **Trunk:** the root, the project as a whole and its goal.
- **Branch:** node with deliverable goal. Contributes to parent goal.
- **Goal and details:** Goal: one line, says why. Details: context, decisions, file links (repo-relative paths), as markdown.
- **Status:** `todo`, `doing`, `done`. One branch is doing (the focus), plus its ancestors. A branch can only be done when all its descendants are done.
- **Estimate:** Effort in t-shirt sizes. `-` -> No estimate. See `bonsai:estimate`
- **Priority** is a row: higher row = higher priority. `bonsai list` shows it as RANK, 0 is highest.
  - A child always ranks above its parent.
  - Done branches never move.
- **Pruned:** moved to the compost, restorable. See `bonsai:prune`
- **Threads:** Conversations between you and the user. See `bonsai:comment`

## Commands

```
bonsai list [--all]                       # to-do and doing by priority (--all adds done)
bonsai show ID                            # one branch as markdown: status, parent, children, goal, details, threads
bonsai status ID todo|doing|done [--confirm TOKEN]
bonsai branch PARENT_ID TITLE [--goal TEXT]   # prints the new id
bonsai move ID --above|--below OTHER
bonsai reparent ID PARENT [--confirm TOKEN]   # moves directly above PARENT
bonsai edit title ID TEXT
bonsai edit goal ID TEXT
bonsai edit details ID TEXT [--append]   # --append adds after a blank line
bonsai edit estimate ID XS|S|M|L|XL|-     # - clears
bonsai prune ID [--confirm TOKEN]
bonsai compost                            # pruned branches, newest first, sub-branches indented
bonsai restore ID PARENT                  # back from the compost, directly above PARENT
bonsai ui                                 # web UI for the user, http://127.0.0.1:8765
```
