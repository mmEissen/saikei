---
name: prune
description: Use in a bonsai project when a branch is not necessary now and must go out of the tree. Examples - a different branch replaces it, the user stops it, or the user decides against it.
---

# Prune

A prune moves a branch and all its sub-branches out of the tree into the compost. `bonsai compost` shows the compost. `bonsai restore ID PARENT` moves a branch back into the tree, after the user agrees.

You cannot prune the trunk. You cannot prune a branch that is done or has done branches below it. A pruned `doing` branch changes to `todo`.

1. Run `bonsai show ID`. Look at its children. The prune removes them also.
2. Tell the user that you want to prune the branch, and the reason. Wait for the user to agree.
3. Run `bonsai prune ID`. This command does not change the tree yet. It shows an error with the branches to prune and a token. This is correct.
4. Show the output to the user.
5. After the user agrees, run `bonsai prune ID --confirm TOKEN`.
6. If the parent now has only done children, ask the user if the parent is done also.
