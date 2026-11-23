# UI render tree — design

Goal (from `goals.md`): the UI can render the tree of goals like defined in the mockup. It also shows the goal ID in the title.

## Intent

The human follows and gardens the project in the web UI while the agent works through the CLI. The tree must show the real project, laid out by the rules in `Notes.md` ("Decisions (from mockups)"), and update live: when the agent runs `aiprojman branch`, the new goal appears in an open page within about a second, without reloading.

This goal is read-only. Clicking a goal (details view), creating, editing and dragging are later goals; the design must not block them.

## Goals, non-goals, anti-goals

- Goals:
  - `aiprojman ui` shows the project's goal tree as SVG, laid out per `Notes.md`.
  - Every goal's label shows its title and ID.
  - The tree updates live after any change to the database (from the CLI, another UI, anything).
- Non-goals: details view, create/edit/drag in the UI, zoom/pan, pruning UI, a JSON API, animation.
- Anti-goals:
  - Layout logic in JavaScript or in templates (it lives in tested Python).
  - Live updates that need a manual reload, or that move the user's view on every update.
  - Any request to a third-party server (CDN) at runtime.

## Constraints

- Project rules: Python 3.14, pyright strict, ruff, pytest, modules not names, test class per public function.
- The UI is local and single-user; Flask's development server (threaded) is the server.
- Data comes from the existing core and database layers: `models.Goal` (`id`, `parent_id`, `title`, `goal`, `status`, `rank`, `pruned_at`), stored rank lower = higher priority, equal = tied; `core.open_project`.
- The database is SQLite in WAL mode; the CLI writes it from other processes.

## Approaches

**Rendering (picked: server-rendered SVG + htmx).**
- **A (picked):** layout in Python, SVG rendered by a Jinja template, htmx swaps the fragment on a server-sent event. Nearly no own JavaScript; layout tested with pytest; later goals (details panel, forms, drag) fit htmx and a small amount of plain JavaScript.
- B: JSON API + layout and rendering in TypeScript (maybe d3), with node tooling (Vite, TypeScript, JS test runner). Richer interaction and animation, but logic in two languages, a second toolchain and a build step in CI/releases.
- Dropped: Alpine.js/Preact from a CDN without build (untestable JS logic); plain `EventSource` + own fetch code (htmx does it and also serves later goals).
- No library provides the layout: priority-defined rows with these edge rules are custom; d3-hierarchy/dagre/ELK lay out by depth.

**Frontend files (picked: vendored).** htmx and its SSE extension, pinned, committed under `src/aiprojman/static/` and shipped in the wheel. Not a CDN (breaks offline, third-party request on every load); no node tooling (only worthwhile with B).

**Testing (picked: layered, syrupy snapshots).**
1. Layout as plain data with unit tests against the `Notes.md` rules.
2. Snapshot tests of the rendered SVG with syrupy in single-file mode (each snapshot a viewable `.svg` file; `pytest --snapshot-update` accepts changes). Alternative inline-snapshot: unwieldy for whole SVGs.
3. Structural checks with the stdlib HTML parser: IDs in labels, htmx/SSE attributes present.
4. The SSE endpoint via Flask's test client.
- Dropped for now: browser tests (Playwright; worth it once drag exists), pixel screenshot comparison (flaky; SVG snapshots cover visuals).

New dev dependency: `syrupy` (approved).

## Design

### Rows

- Shown goals: all goals with `pruned_at` unset (to do, doing, done). Pruned goals and their descendants are hidden.
- Row = priority level: goals with equal stored rank share a row; rows ordered by rank, lowest stored rank (highest priority) at the top. Row 0 is the top.
- The layout must not crash or loop on data that breaks the ordering rules (e.g. a child ranked below its parent — not producible today, but possible after manual edits). Such goals are still drawn; the edge may then run downwards. (Builder decides the exact drawing.)

### Reference mockup

`docs/mockups/goal-tree.html` is the final mockup (static, example data, open it in a browser). Its `layout` and render code are the reference for this port: placement, edge drawing, geometry, colours. The tree should look like it; where the mockup and `Notes.md` disagree, `Notes.md` wins. Differences to the mockup: real data instead of example data, label `"{title} (#{id})"`, system fonts instead of web fonts (no CDN), no stat line.

### Layout (port of the mockup algorithm)

A grid of rows × columns. Each cell holds at most one marker: `S` (a goal's square), `L` (label), `V` (vertical trunk), `H` (horizontal edge). Label width in columns: `ceil((14 + len(label) * 5.6) / 14)`, where the label is the displayed text (see Rendering).

Goals are placed depth-first from the root; children in order of row (top first), ties by ID. The root gets column 0; every other goal is placed with its parent's trunk column `tx` (the parent's column). Its column `c` is the smallest `c > tx` such that:

1. **own cells free:** cells `(row, c .. c + label_cols)` are empty (any marker blocks);
2. **trunk free:** if the goal has children, cells `(r, c)` for `r` from the topmost child's row to `row - 1` hold no `S` or `V` (a trunk may pass behind labels and cross horizontal edges, never through a square or another trunk);
3. **incoming edge free:** unless the goal enters from a tie branch (below), cells `(row, tx+1 .. c-1)` hold no `S` or `L`;
4. **corners free:** for each child, cell `(child.row, c)` holds no `S` or `L`.

Then mark: incoming edge cells `H` (count a crossing where a `V` already is), `S` at `(row, c)`, `L` for the label cells, and the trunk cells `V` (count a crossing where any marker already is). Then place the children.

Edges (all orthogonal, rounded corners, entering every child from its left edge):

- **Single child on its row:** from the parent's top edge straight up the trunk; at the child's row turn right into the child's left edge.
- **Tied siblings** (several children of one parent on one row): the trunk branches right in the gap below their row; the branch rises just left of each tied goal (5 px left of its square) and kinks right into its left edge. Interior ones are T-junctions off the branch; the last one turns with a rounded corner.
- **Ties across different parents** need no special case: each enters from its own parent; rule 3 pushes the second one right of the first one's label.
- The trunk ends at the topmost child (at its row for a single child, at the gap below its row for a tie group).

Crossing edges are intended (they show interleaved branches); the layout reports the crossing count but does not avoid crossings beyond the rules above.

Pixel geometry (from the mockup): `ROW = 15`, `COL = 14`, `NODE = 9` (square size; root `13`), `PAD = 20`, corner radius `4`, label font size 10 px. `x = PAD + col * COL`, `y = PAD + row * ROW + ROW / 2`; `(x, y)` is the centre of the goal's square. Label cells `c .. c + label_cols` are inclusive on both ends (as in the mockup's `for i in 0..lc`).

Output: a plain Python structure (frozen dataclasses): per goal its id, row, column, x/y, label, status and whether it is the root; per edge its SVG path; the canvas width/height; the crossing count. No SVG strings in the layout code.

### Rendering

- Label: `"{title} (#{id})"` — consistent with `aiprojman show`'s heading.
- Colours: green = done, orange = doing, blue = to do. Palettes from the mockup:
  - light: background `#ffffff` (tree panel), text `#1d232b`, muted `#6c7480`, edge `#a7b0bb`, done `#3f9a5b`, to do `#3b74d1`, doing `#e0832a`
  - dark (`prefers-color-scheme: dark`): background `#1a1f26`, text `#e4e8ee`, muted `#8c95a1`, edge `#56616e`, done `#5cbf7b`, to do `#6a9cf0`, doing `#f29d4b`
- The SVG carries its own `<style>` with these colours (both schemes), so the fragment is self-contained and every snapshot `.svg` shows the colours. `static/` CSS holds only the page chrome (header, legend, scroll container).
- Fonts: the system UI font stack (`system-ui, sans-serif`); no web fonts.
- Done labels muted, doing labels medium weight, root label bold and 12 px.
- Labels get a halo (stroke in the background colour) so trunks passing behind them stay readable.
- No fade, no shading bands (both dropped in the mockup discussion).
- Page: a header with the root goal's title, a small legend (the three colours), and the tree in a scroll container. On first load the container is scrolled to the bottom (the root and current work); live updates keep the user's scroll position.

### Live updates

- Endpoint `GET /events`: a `text/event-stream` response. The server holds its own connection to the database and checks `PRAGMA data_version` about every 0.5 s; when it changes, it sends an event `tree-changed`. It also sends a comment line as a heartbeat about every 15 s.
- The page subscribes with htmx's SSE extension; the tree container re-fetches `GET /tree` (the SVG fragment) on `tree-changed` and swaps only the SVG inside the scroll container.
- **Scroll anchoring (decided: keep the bottom in place).** New goals add rows above their parent, pushing everything below them down. Before a swap the page records the distance from the scroll container's bottom (`scrollHeight - scrollTop`) and restores it after the swap (htmx `htmx:beforeSwap` / `htmx:afterSwap` events). At the bottom, the view stays at the bottom; scrolled up, the rows near the bottom of the view stay put. This is the page's only own JavaScript (a few lines in `static/`). Rejected: htmx's default (keep `scrollTop`), which makes the view creep upward one row per new goal.
- `GET /` renders the full page including the current tree.
- If the database cannot be read, `/tree` answers 500 and the old tree stays (htmx default); the browser's `EventSource` reconnects on its own.

### Wiring

- `web.create_app(database: pathlib.Path) -> flask.Flask`: the app knows its project database and opens it with `db.open_database`.
- `aiprojman ui` passes the project found from the current folder (it already checks a project exists).
- Static files served by Flask from `src/aiprojman/static/` (htmx, the SSE extension, the page's CSS).

## Tests

- Layout unit tests on crafted trees: child above parent in rows; ties share a row; tied siblings enter from below; every edge ends at its child's left edge; no incoming edge or trunk corner over another goal's square or label; no trunk through a square; a tie across parents spaced past the first label; pruned goals and their descendants absent; data with a child below its parent does not crash.
- Snapshot tests (syrupy, single `.svg` files): a simple tree, ties, interleaving branches, all three statuses.
- Structural checks: each goal's label contains `(#id)`; the page has the SSE connection and the swap target.
- `/events`: a change written through core produces `tree-changed`; no change produces no event within a short window.
- `aiprojman ui` wiring: the app is created with the found project's database.
- Scroll anchoring: no browser tests in this goal, so the script is checked structurally (the page loads it; it listens to `htmx:beforeSwap`/`htmx:afterSwap` on the scroll container) and by hand (keep the page open, run `aiprojman branch` a few times, view stays at the bottom).

## Left to the builder

- Module split (e.g. `layout.py` for the layout, rendering in `web.py` and templates).
- Exact SVG/CSS details within the colours and geometry above.
- How the SSE loop is structured and stopped (generator, polling interval within "about 0.5 s").
- How tests drive the SSE stream (reading the first chunks with a timeout).
- The exact drawing of edges for data that breaks the ordering rules.
