# Status dropdown in the branch panel (#48)

## Why
UI cleanup. The row of status pills plus the prune button is clutter. The status square used everywhere else can do the same job.

## Goals
- The panel header starts with the branch's status square, as tree labels do: `[■] Title #id ×`.
- Clicking the square, or pressing Enter/Space on it, opens a menu with three items: `■ todo`, `■ doing`, `■ done`. The current status is marked.
- Choosing an item POSTs `/branches/ID/status` the same way the pills do now. The confirm flow doesn't change.
- Prune becomes a small red `✂ prune` button at the panel's bottom right, on the same line as the save status. It only appears for non-root branches, as now.
- The `.status-buttons` row and its CSS are removed.

## Non-goals
- No server or route changes.
- The confirm boxes stay where they are (below the header).

## Approaches
1. **Button + native popover** (chosen): `<button popovertarget>` on the square, a `popover` menu with `hx-post` buttons. The browser handles outside-click and Esc to close, and draws the menu on top of everything. Small JS places the menu under the square and adds arrow-key movement.
2. `<details>`/`<summary>`: needs hand-written outside-click and Esc handling, and the panel can clip the menu.
3. Hand-rolled div: rebuilds everything popover gives for free.

## Details
- Accessibility: the trigger is a `<button aria-label="Status: doing" aria-haspopup="menu">`. The menu is `role="menu"`, its items are `role="menuitemradio"` with `aria-checked`. Opening focuses the current item, Up/Down move between items, Esc returns focus to the square (native popover).
- The trigger square is the same size as in the header text and gets the same hover/focus box as labels.
- The panel reloads after a status POST, so the menu disappears with it.

## Left to the builder
- Exact menu styling (keep it close to `.ref` labels: small font, rounded hover box).
- Placement code: anchor below-left of the square, via JS on the `toggle` event.
