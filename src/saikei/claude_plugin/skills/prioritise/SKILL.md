---
name: prioritise
description: Use in a bonsai project when the order of work should change - the user asks to reorder, something became urgent, or a branch turns out to depend on another.
---

# Prioritise

1. Run `bonsai list` to see the current order.
2. Propose the change in plain words ("move #12 above #9 because ...") and
   wait for the user's OK.
3. Apply it:
   - `bonsai move ID --above OTHER`: new row just above OTHER's row.
   - `bonsai move ID --below OTHER`: new row just below OTHER's row.
   - `bonsai move ID --tie OTHER`: into OTHER's row, meaning "order not
     decided yet".
4. Rules the CLI enforces: a branch stays above its parent and below the
   done branches; sub-branches that would end up below it move up with it;
   done branches and the trunk never move. If the CLI prints a note that the
   branch was placed elsewhere, tell the user.
5. Run `bonsai list` and show the user the new order.
