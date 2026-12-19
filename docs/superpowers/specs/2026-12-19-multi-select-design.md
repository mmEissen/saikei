# Multi-select (#141)

## Intent
Select several branches and drag them together to reprioritise or reparent, instead of one drag per branch.

## Design
- Cmd-click (ctrl elsewhere) toggles a branch in the selection; it does not open the panel. Plain click clears the selection and opens the panel. Escape clears it. Done branches and the trunk are not selectable.
- Shift-click (user picked: siblings only) selects the open siblings of the anchor (last clicked branch) whose rows lie between the anchor and the clicked branch. Shift-click on a non-sibling adds just that branch.
- Dragging a selected branch drags the whole selection. A selected branch whose ancestor is also selected travels with that ancestor.
- Reprioritise: the selection lands in consecutive rows at the drop spot, keeping its current order; the block is clamped above the lowest outside parent and below the done rows.
- Reparent: every selected branch goes under the target; one combined confirm when statuses change.
- Shift-drag still brings open sub-branches along, for every selected branch.
- One multi-move is one undo step.

## Approaches
- Shift range: (a) all open branches between the rows; (b) siblings only. User picked (b).
- Server: loop the single-branch endpoints from the page (several undo steps, partial failure) vs. core functions that take a list of branches in one write. Picked the list: one undo step, all-or-nothing.

## Left to the builder
- Selection styling; endpoint shape for the list.
