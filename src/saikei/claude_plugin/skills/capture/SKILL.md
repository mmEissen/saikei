---
name: capture
description: Use in a bonsai project when a new idea, bug, or follow-up task occurs that is not part of the current task. This skill records the item in the tree. Do not start the item.
---

# Capture

1. Do not start work on the new item. Complete or stop the current task first.
2. Run `bonsai list`. If necessary, run `bonsai list --all`.
3. Find the branch that the new item helps to complete. That branch is the parent.
4. Tell the user the parent, the title, a goal of one sentence, and the estimate: the time that one engineer needs for all of it (XS ≪ 1 hour, S ~ 1 hour, M ~ 1 day, L ~ 1 week, XL ≫ 1 week).
5. Wait for the user to agree.
6. Run `bonsai branch PARENT_ID "TITLE" --goal "GOAL"`.
7. Run `bonsai edit estimate NEW_ID SIZE`.
8. The new branch is directly above its parent. If it must be in a different position, use `bonsai:prioritise`.
9. Go back to the current task.
