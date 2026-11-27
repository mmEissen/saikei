---
name: prioritise
description: Use in a bonsai project when the order of work must change. Examples - the user asks for a new order, a task becomes urgent, or a branch depends on a different branch.
---

# Prioritise

1. Run `bonsai list` to see the current order.
2. Tell the user the change and the reason, for example: "move #12 above #9 because ...". Wait for the user to agree.
3. Do the change:
   - `bonsai move ID --above OTHER` puts the branch in a new row directly above the row of OTHER.
   - `bonsai move ID --below OTHER` puts the branch in a new row directly below the row of OTHER.
4. The CLI applies these rules:
   - A branch stays above its parent and below the done branches.
   - Sub-branches that are then below the branch move up with it.
   - Done branches and the trunk do not move.
5. If the CLI shows a note that the branch is in a different position, tell the user.
6. Run `bonsai list`. Show the new order to the user.
