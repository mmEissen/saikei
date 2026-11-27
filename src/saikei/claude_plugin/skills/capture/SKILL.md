---
name: capture
description: Use in a bonsai project when a new idea, bug, or follow-up comes up that is outside the current task, so it is recorded in the tree instead of forgotten or started.
---

# Capture

1. Do not switch to the new thing. Finish or pause the current task first.
2. Run `bonsai list` (`bonsai list --all` if needed) and find the branch whose goal the new item contributes to. That is the parent.
3. Propose to the user: parent, title, one-sentence goal, estimate (see `bonsai:estimate`). Wait for their OK.
4. Run `bonsai branch PARENT_ID "TITLE" --goal "GOAL"`, then `bonsai edit estimate NEW_ID SIZE`. It ranks directly above its parent; if it belongs elsewhere, suggest a position with `bonsai:prioritise`.
5. Return to the current task.
