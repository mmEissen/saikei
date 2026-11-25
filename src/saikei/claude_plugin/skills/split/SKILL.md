---
name: split
description: Use in a bonsai project when a branch is too big or vague to start, when the user asks to break a goal down, or when planning reveals separate deliverables.
---

# Split a branch

1. Run `bonsai show ID` and read its goal and its parent's goal.
2. Split only the branch that is next up. Leave future work coarse.
3. Draft sub-branches. Each one:
   - delivers one thing a user could notice or check;
   - contributes to the parent's goal; together they achieve it;
   - has a short title and a one or two sentence goal saying what is done
     when it is done;
   - has an estimate (see `bonsai:using-bonsai`); an XL is still too big,
     split it further.
   Existing branches elsewhere that belong under it can join the list as
   moves (`bonsai reparent ID PARENT`).
4. Propose the list to the user, in the order you'd do them. Wait for their
   OK and edits.
5. Create each agreed sub-branch with
   `bonsai branch ID "TITLE" --goal "GOAL"`, in the order you'd do them: the
   first created ranks highest. Set each one's estimate with
   `bonsai edit estimate NEW_ID SIZE`. Move agreed existing branches with
   `bonsai reparent ID PARENT`.
6. Run `bonsai list` and show the user the result.
