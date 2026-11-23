Projects form a tree structure:
- The root of the tree is the trunk: the project as a whole, with its goal
- Each child node is a branch with one deliverable goal that contributes towards its parent's goal

I want a UI to represent that

However it also needs to represent priorities:
- Highest priority nodes should be represented high up

Managing the project becomes gardening:
- Adding branches to split a goal into sub-branches
- pruning the branches that are no longer relevant
- reordering priorities

Possible representations:
- a tree with the root at the bottom, leaves on top
  - priorities become represented by pulling up the nodes to the top and lengthening the edges

## Decisions (from mockups)

Priority:
- Each branch has a priority level. Higher row = higher priority.
- A child is always above its parent. Moving a branch lifts only the descendants that would end up below it, stacked directly above it in their own order; moving a parent down leaves its children where they are.
- Done branches never move; their order records the order work was done. To-do and doing branches stay below the done rows.
- Done > doing > to do. Done implies it was higher priority.
- Exception: a doing branch sits below its own to-do descendants (child rule wins).
- Only one subtree is doing (the focus), plus the path from it up to the root.
- Branches may interleave: a child of a lower branch can rank above a child of a higher branch.
- Ties are allowed and mean "order not decided yet". Tied branches share one row, side by side.
- Guideline, not enforced: refine to-do branches just in time. Ideally only the next-up branch gets split into detail and future work stays coarse, so most nodes are done. In practice this gets broken, e.g. when an external event suddenly makes a branch more important.

Layout:
- Root bottom-left, children up and to the right.
- Siblings share a column; higher-priority sibling is placed first.
- Edges are orthogonal with rounded corners: leave the parent at its top edge, go up, enter the child's left edge. Every edge enters its child from the left.
- Single child: the stem turns right at the child's row straight into it.
- Tied siblings: the stem forks right in the gap below their row; the fork rises just left of each tied branch and kinks right into its left edge.
- Edges cross where branches interleave. This is intended: crossings show "bad" splits where parts of different branches are solved out of order.
- Stems may cross other edges and pass behind labels, but never run through another branch's square (it would look like a parent link). Sideways edges never run over another branch's square or label, and a stem never turns a corner inside a label.
- A branch only shifts right of its sibling column when one of the rules above would otherwise break. This also spaces out ties between branches with different parents.
- Colours: green = done, orange = doing, blue = to do.
- Pruned branches are hidden by default.

Open:
- Count crossings per branch as a "re-split" hint?
- Mark crossing points so they read as intended, not as accidental overlaps?
