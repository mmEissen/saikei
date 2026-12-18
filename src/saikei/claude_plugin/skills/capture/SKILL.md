---
name: capture
description: Use in a bonsai project when a new idea, bug, or follow-up task occurs that is not part of the current task.
---

# Capture

1. Do not start work on the new item. Complete or stop the current task first.
2. Run `bonsai list`. If necessary, run `bonsai list --all`.
3. Find the branch that the new item helps to complete. That branch is the parent.
4. Run `bonsai branch PARENT_ID "TITLE" --goal "GOAL"`. The goal is one sentence.
5. Run `bonsai edit estimate NEW_ID SIZE`: the time that one engineer needs for all of it (XS ≪ 1 hour, S ~ 1 hour, M ~ 1 day, L ~ 1 week, XL ≫ 1 week).
6. The new branch is directly above its parent. If it must be in a different position, use `bonsai:prioritise`.
7. Tell the user the parent, the title, the goal, and the estimate. Run `bonsai commit` (see "Changes to the tree").
8. Go back to the current task.
