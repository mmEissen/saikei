# Tree nodes as HTML (#46)

## Why
Hover highlight (#45) needs a rounded box around square + title. SVG cannot size a box
to its text; HTML can. Rendering nodes as HTML also lets the tree and the panel's
parent/children lists share one label style.

## Goals
- Branch nodes are HTML elements, absolutely positioned at the layout's coordinates,
  over one SVG layer that draws only the edges.
- Each node is a box sized to its content (padding, rounded corners, panel-coloured
  background). Its whole box is the click/drag/hover area.
- Tree nodes and panel links (`.ref`) use the same markup: status square, title, grey id.
- Everything that works today keeps working: click opens panel, keyboard focus + Enter,
  selected outline, drag to reprioritise with drop indicator, live refresh, scroll anchor.

## Non-goals
- No hover highlight yet (that is #45, CSS on top of this).
- No layout changes: `layout.py` keeps estimating label width for grid columns.

## Accepted side effect
The opaque node box hides edges that run under labels (#44 symptom). Agreed fine.

## Approaches
- Hybrid: HTML nodes over SVG edges. **Chosen.**
- `<foreignObject>` inside SVG: still needs fixed sizes; Safari bugs with transformed
  groups.
- Keep SVG, measure text with JS `getBBox()`: works, but keeps two label styles and the
  measuring loop.

## Design
- `templates/tree.svg` → `templates/tree.html`: a `div.branch-tree` sized to
  `tree.width × tree.height`, containing `<svg class="edges">` (paths as today) and one
  `<a class="ref branch">` per node, `style="left:…;top:…"`, with the same `data-*`,
  `hx-get`, `aria-label` as now. Root gets the larger square and font.
- One macro for the label (square + title + id), used by the tree and by `branch.html`.
- `/tree` serves `text/html`. Snapshot fixture stores `.html` files; snapshots re-baselined.
- Tree colours move from the SVG `<style>` into `page.css` (variables already exist there).
- `page.js` drag code: positions from `getBoundingClientRect`/`offsetTop` instead of SVG
  coordinates, CSS `transform: translateY` while dragging, drop indicator is a `div`.
  Selected marker targets the square. Enter on a link opens natively; Space handler kept.

## Left to the builder
Exact padding/offsets so squares stay where they are today; node box height must fit
the 15px row.
