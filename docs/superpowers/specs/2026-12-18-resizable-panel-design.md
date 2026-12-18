# Resizable side panel (#143)

## Intent
Drag the side panel wider or narrower, e.g. for long details. Desktop only: one panel layout for every window size.

## Design (user picked B: no upper limit beyond keeping the handle reachable)
- A thin handle on the panel's left edge (`role="separator"`, focusable). Drag it to resize; cursor `col-resize`.
- Width limits: at least 280px; at most the window width minus 48px (handle stays reachable).
- Keyboard: arrow keys change the width by 16px (Left wider, Right narrower). Double-click resets to 360px.
- The width is stored in `localStorage` and restored on load (per origin, so per running UI).
- The narrow-window overlay (`@media (max-width: 800px)` fixed panel) is removed; the panel always sits beside the tree.

## Non-goals
- Phone/touch layouts. Resizing the tree canvas or other areas.

## Approaches
- A. Width capped to leave the tree ~200px: rejected by the user.
- B. No cap beyond handle reachability: picked.

## Left to the builder
- Handle placement in the DOM (sibling before `#panel`, since htmx replaces the panel's content) and hiding it while the panel is empty.
