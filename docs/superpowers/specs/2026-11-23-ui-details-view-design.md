# UI details view — design

Goal (from `goals.md`): when clicking a goal in the UI it opens a details view for that goal to the side, showing the root goal.

## Intent

Read one goal in full without leaving the tree. Read-only now; the panel is where "Create goal UI" and "Edit goal" will live later.

## Approaches

- htmx fragment into a side panel (picked): consistent with the tree (server-rendered, tested in Python); a few lines added to `page.js` for selection, Escape and the URL hash.
- Rejected: a separate goal page (leaves the tree); client-side rendering from JSON (against the server-rendered approach chosen for the tree).

## Design

- **Core:** `GoalDetails.children` becomes `tuple[core.GoalRef, ...]` with `GoalRef(id: int, title: str)`, priority order as before; `aiprojman show` keeps printing IDs.
- **`GET /goals/<id>`:** the panel fragment (HTML): `title (#id)`, status, parent link, children links, and a "Root goal" section with the goal text rendered from markdown. `404` when the goal does not exist or is not shown in the tree (pruned, or below a pruned goal).
- **Markdown safety:** goal text is HTML-escaped before markdown rendering, so raw HTML (e.g. `<script>`) shows as text; markdown syntax (emphasis, lists, links) still works. Empty text shows `(none)`.
- **Opening:** each goal in the tree (square and label) is clickable and keyboard-focusable; clicking loads its panel. Parent/children links in the panel switch the panel.
- **Selection:** the open goal is outlined in the tree; the outline survives live tree swaps.
- **Closing:** a × button and the Escape key.
- **URL:** the open goal is in the hash (`#goal-15`); loading the page with a hash opens that panel.
- **Live:** on `tree-changed` an open panel reloads too; a `404` on reload closes it.
- **Layout:** panel beside the tree (about 360 px wide); on narrow windows it overlays the tree.

## Non-goals

Editing or creating in the panel, rendering markdown in the CLI, showing pruned goals.

## Tests

- Core: `get_goal` children carry titles; CLI `show` output unchanged.
- `/goals/<id>`: HTML snapshot; title with ID, parent and children links pointing at `/goals/<id>`, markdown rendered, raw HTML escaped, `(none)` for empty text, 404 for missing and for pruned/below-pruned goals.
- Tree: every goal is clickable (`hx-get="/goals/<id>"`), carries `data-goal-id`, and is focusable; snapshots updated.
- Page: panel container present inside the SSE container; `page.js` handles the hash, Escape, selection and the 404 close.
- Browser behaviour (click, Escape, hash, live reload of the panel): manual check, as for the tree.
