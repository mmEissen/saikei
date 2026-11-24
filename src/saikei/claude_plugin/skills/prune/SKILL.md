---
name: prune
description: Use in a bonsai project when a branch is no longer relevant - superseded, abandoned, or decided against - and should leave the tree.
---

# Prune

Pruning removes a branch and all its sub-branches for good. The trunk cannot
be pruned.

1. Run `bonsai show ID` and check its children: they go too.
2. Propose the prune to the user with the reason. Wait for their OK.
3. Run `bonsai prune ID`. It changes nothing yet and exits with an error
   showing what would be pruned and a token. That is expected.
4. Show the user that output. After their OK, run
   `bonsai prune ID --confirm TOKEN`.
5. If the parent now has only done children, ask the user whether the
   parent is done too.
