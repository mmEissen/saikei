---
name: split
description: Use in a bonsai project when a branch is too large or not clear enough to start, when the user asks you to split a goal, or when a plan shows separate deliverables.
---

# Split a branch

1. Run `bonsai show ID`. Read its goal and the goal of its parent.
2. Split only the next branch. Do not split future work into small parts.
3. Write a list of sub-branches. Each sub-branch must:
   - give one result that a user can see or check;
   - help to complete the goal of the parent (all sub-branches together complete it);
   - have a short title and a goal of one or two sentences. The goal tells what is done when the sub-branch is done;
   - have an estimate: the time that one engineer needs for all of it (XS ≪ 1 hour, S ~ 1 hour, M ~ 1 day, L ~ 1 week, XL ≫ 1 week). If a sub-branch is XL, split it more.
4. If branches in a different part of the tree belong under the branch, add them to the list as moves (`bonsai reparent ID PARENT`).
5. Tell the user the list, in the order that you will do the sub-branches. Wait for the user to agree or to change the list.
6. For each sub-branch that the user agreed to, run `bonsai branch ID "TITLE" --goal "GOAL"`. Use the order of the list: the first sub-branch gets the highest rank.
7. For each new sub-branch, run `bonsai edit estimate NEW_ID SIZE`.
8. For each move that the user agreed to, run `bonsai reparent ID PARENT`.
9. Run `bonsai list`. Show the result to the user.
