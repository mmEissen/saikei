# UI Render Tree Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `aiprojman ui` shows the project's goal tree as server-rendered SVG, laid out like the mockup, and updates it live over SSE.

**Architecture:** `layout.py` turns plain goal records into positions and edge paths (pure, no SVG). `core.tree_nodes` reads the goals. `web.py` renders the SVG fragment and page with Jinja, serves `/`, `/tree`, `/events`, and the vendored htmx files. A few lines of page JavaScript keep the scroll anchored to the bottom.

**Tech Stack:** Python 3.14, Flask/Jinja, SQLAlchemy 2, htmx + htmx SSE extension (vendored), pytest, syrupy, pyright strict.

**Spec:** `docs/superpowers/specs/2026-11-23-ui-render-tree-design.md` (reference code: `docs/mockups/goal-tree.html`, functions `layout` and the render block)

## Global Constraints

- Shown goals: `pruned_at` unset and no pruned ancestor. Statuses to do, doing, done all shown.
- Rows: dense over distinct stored ranks of shown goals, lowest stored rank = row 0 (top). Ties = same row.
- Geometry: `ROW = 15`, `COL = 14`, `NODE = 9` (root `13`), `PAD = 20`, corner radius `4`, label font 10 px (root 12 px bold); `x = PAD + col*COL`, `y = PAD + row*ROW + ROW/2` is the square's centre; label width in columns `ceil((14 + len(label)*5.6)/14)`, label cells `c..c+label_cols` inclusive.
- Label text: `f"{title} (#{id})"`.
- Placement rules 1–4 and edge shapes exactly as in the spec's Layout section.
- Palettes (light/dark) exactly as in the spec; inside the SVG's own `<style>`; system fonts only.
- No runtime request to any third-party host; htmx `2.0.4` and htmx-ext-sse `2.2.2` vendored under `src/aiprojman/static/`.
- SSE: event name `tree-changed`; poll `PRAGMA data_version` about every 0.5 s; heartbeat comment about every 15 s.
- Import modules, not names; strict typing; test class per public function; arrange/act/assert.
- Before every commit: `poetry run ruff format && poetry run ruff check && poetry run pyright && poetry run pytest` all pass.

## Review Focus

- A goal whose parent is pruned (but itself isn't) → hidden with the whole pruned subtree, not drawn as an orphan at column 0. Test in Task 2 (`core.tree_nodes`).
- Data where a child ranks below its parent (manual edit) → layout terminates and draws every goal; no exception, no infinite loop. Test in Task 1.
- Titles containing `<`, `&` or quotes → escaped in the SVG (Jinja autoescape stays on; nothing marked safe). Test in Task 2.
- `/events` with an unchanged database → only heartbeats, no `tree-changed`; the stream doesn't block the server for other requests (threaded dev server). Test in Task 3.
- An empty or unreadable database at `/tree` → 500, no traceback page with internals beyond Flask's default; the old tree stays in the browser (htmx default). Covered by reasoning in Task 3; no test (htmx client behaviour).

---

### Task 1: Layout

**Files:**
- Create: `src/aiprojman/layout.py`
- Test: `tests/test_layout.py`

**Interfaces:**
- Produces:
  - `@dataclasses.dataclass(frozen=True) class layout.Node`: `id: int`, `parent_id: int | None`, `title: str`, `status: models.Status`, `rank: int`
  - `@dataclasses.dataclass(frozen=True) class layout.PlacedGoal`: `id: int`, `row: int`, `col: int`, `x: float`, `y: float`, `label: str`, `status: models.Status`, `is_root: bool`
  - `@dataclasses.dataclass(frozen=True) class layout.Tree`: `goals: tuple[PlacedGoal, ...]`, `edge_paths: tuple[str, ...]` (SVG path `d` strings), `width: float`, `height: float`, `crossings: int`
  - `layout.layout_tree(nodes: collections.abc.Sequence[Node]) -> Tree` (empty sequence → empty `Tree` with only padding size)
  - constants `layout.ROW`, `COL`, `NODE`, `ROOT_NODE`, `PAD`

- [ ] **Step 1: Write the failing tests** (small builder helper in the test file creating `Node`s from `(id, parent_id, rank)` tuples; titles `f"G{id}"`)

`class TestLayoutTree`:
- `test_happy_path`: root 1 (rank 0), children 2 (rank -2), 3 (rank -1) → rows `{2: 0, 3: 1, 1: 2}`; root col 0; children col 1; labels `"G2 (#2)"` etc.; `x == PAD + col*COL`, `y == PAD + row*ROW + ROW/2`.
- `test_ties_share_a_row`: children 2 and 3 both rank -1 → same row; 3's col > 2's col + 2's label columns.
- `test_tied_siblings_enter_from_below`: for the tie above, the edge path into each tied child ends at that child's left edge (`x - NODE/2`, `y`) and contains a point below the row (y = row's bottom gap).
- `test_every_edge_ends_at_child_left_edge`: on the interleave fixture (below), each child's incoming path ends at `(x - NODE/2, y)`.
- `test_no_edge_over_squares_or_labels`: interleave fixture: rebuild the occupancy from the result (squares and label spans per row) and check no single-child incoming horizontal segment and no trunk corner lies inside another goal's square or label span; no trunk passes a square.
- `test_tie_across_parents_spaced`: two parents with one child each, children tied → second child's col > first child's col + its label columns.
- `test_child_below_parent_terminates`: child rank 5, parent rank 0 → returns, both goals placed.
- `test_empty`: `layout_tree([])` → no goals, no edges.

Interleave fixture: root 1 (rank 0); A 2 (-3) and B 3 (-2) children of 1; A's children 4 (-6) and 5 (-4); B's child 6 (-5). Rows top to bottom: 4, 6, 5, A, B, root — B's child sits between A's children, every child above its parent.

- [ ] **Step 2: Run tests to verify they fail**

Run: `poetry run pytest tests/test_layout.py -q`
Expected: FAIL, `No module named 'aiprojman.layout'`.

- [ ] **Step 3: Implement `layout_tree` in `src/aiprojman/layout.py`**

Port the mockup's `layout` (placement with `ownFree`, `trunkFree`, `edgeFree`, `cornersFree`) and its render block (trunk path, single-child corner, tie branch with 5 px rise and kink) to Python, emitting path strings instead of DOM nodes. Guard the child-below-parent case so the trunk loop runs over an empty range and placement still terminates.

- [ ] **Step 4: Run tests**

Run: `poetry run pytest -q`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add src/aiprojman/layout.py tests/test_layout.py
git commit -m "feat: add goal tree layout"
```

### Task 2: Render the tree in the web UI

**Files:**
- Modify: `pyproject.toml`, `poetry.lock` (`poetry add --group dev syrupy`)
- Modify: `src/aiprojman/core.py` (`tree_nodes`), `src/aiprojman/web.py`, `src/aiprojman/cli.py` (`ui` passes the database)
- Create: `src/aiprojman/templates/tree.svg.j2`, rewrite `src/aiprojman/templates/index.html`
- Create: `src/aiprojman/static/htmx.min.js` (2.0.4), `src/aiprojman/static/sse.js` (htmx-ext-sse 2.2.2), `src/aiprojman/static/README.md` (source URLs, versions, sha256), `src/aiprojman/static/page.css`
- Test: `tests/test_core.py`, `tests/test_web.py`, `tests/test_cli.py`, snapshots under `tests/__snapshots__/`

**Interfaces:**
- Consumes: `layout.Node`, `layout.layout_tree`, `layout.Tree`.
- Produces:
  - `core.tree_nodes(engine: sqlalchemy.Engine) -> list[layout.Node]` (shown goals only)
  - `web.create_app(database: pathlib.Path) -> flask.Flask`; routes `GET /` (page) and `GET /tree` (SVG fragment, `image/svg+xml`)
  - `web.run(database: pathlib.Path, host: str, port: int) -> None`
  - `db.find_database` result passed by `aiprojman ui`

- [ ] **Step 1: Vendor htmx**

Download `https://unpkg.com/htmx.org@2.0.4/dist/htmx.min.js` and `https://unpkg.com/htmx-ext-sse@2.2.2/sse.js` into `src/aiprojman/static/`; record URLs, versions and `shasum -a 256` in `static/README.md`. Add syrupy: `poetry add --group dev syrupy`.

- [ ] **Step 2: Write the failing tests**

`tests/test_core.py`, `class TestTreeNodes`: root with children A, B, A's child C; prune A → nodes are Root and B only (C hidden with its pruned parent); a done goal is included.

`tests/test_web.py` (fixture: `core.init_project(tmp_path, "Root")` plus a few `create_goal` calls; `client = web.create_app(database).test_client()`):
- `class TestTree`: `test_happy_path` → `/tree` status 200, content type `image/svg+xml`, body equals the snapshot (`snapshot.use_extension(SVGSnapshotExtension)`, a `syrupy.extensions.single_file.SingleFileSnapshotExtension` subclass with `_file_extension = "svg"` and text write mode, defined in `tests/conftest.py`); further snapshot tests for ties, interleaving, and all three statuses (statuses/ranks set directly in a session).
- `test_labels_carry_ids`: parse with `html.parser.HTMLParser` subclass → every `<text>` label ends with `(#<id>)`.
- `test_escapes_titles`: title `a<b & "c"` → raw body contains `a&lt;b &amp; &#34;c&#34;` (or Jinja's equivalent escapes) and no `<b`.
- `class TestIndex`: `/` 200; contains the root title in the header, the legend, the tree container with `hx-ext="sse"`, `sse-connect="/events"`, and an element with `hx-get="/tree"` and `hx-trigger="sse:tree-changed"`; script tags point to `/static/htmx.min.js` and `/static/sse.js` (no `http` URLs).

`tests/test_cli.py`: `TestUi` — the fake `web.run` now records `(database, host, port)`; `test_happy_path` asserts the database is the project's `.aiprojman/aiprojman.db`.

- [ ] **Step 3: Run tests to verify they fail**

Run: `poetry run pytest -q`
Expected: FAIL (`tree_nodes`, `/tree`, new `create_app` signature missing).

- [ ] **Step 4: Implement**

`core.tree_nodes`: query non-pruned goals, then drop any whose ancestor chain hits a pruned or missing goal. `web.create_app(database)`: open the engine once (`db.open_database`), `/tree` renders `tree.svg.j2` from `layout.layout_tree(core.tree_nodes(engine))`; `/` renders the page including the same fragment. SVG `<style>` holds both palettes (`@media (prefers-color-scheme: dark)`), label halo, edge style. `page.css` holds header, legend and the scroll container. First-load scroll to the bottom comes with `page.js` in Task 3.

- [ ] **Step 5: Run tests, create snapshots, look at them**

Run: `poetry run pytest --snapshot-update -q` then `poetry run pytest -q`
Expected: snapshots written under `tests/__snapshots__/`, then all PASS. Open each `.svg` and compare with `docs/mockups/goal-tree.html` (shapes, colours, edges entering from the left, ties from below).

- [ ] **Step 6: Run all checks, commit**

Run: `poetry run ruff format && poetry run ruff check && poetry run pyright && poetry run pytest -q`
Expected: all clean, all PASS.

```bash
git add pyproject.toml poetry.lock src/aiprojman tests
git commit -m "feat: render the goal tree in the web ui"
```

### Task 3: Live updates and scroll anchoring

**Files:**
- Modify: `src/aiprojman/web.py`, `src/aiprojman/templates/index.html`
- Create: `src/aiprojman/static/page.js`
- Test: `tests/test_web.py`

**Interfaces:**
- Consumes: `web.create_app(database)`, the engine it holds.
- Produces: `GET /events` (`text/event-stream`), event `tree-changed`; `web.POLL_SECONDS: float = 0.5`, `web.HEARTBEAT_SECONDS: float = 15.0` (module constants so tests can shorten them via monkeypatch).

- [ ] **Step 1: Write the failing tests**

`class TestEvents` (monkeypatch `web.POLL_SECONDS` to `0.05`, `web.HEARTBEAT_SECONDS` to `0.2`; read the streamed response iterator in a thread or with a deadline):
- `test_happy_path`: open `/events`, then `core.create_goal(...)` through a second engine → within 2 s a chunk contains `event: tree-changed`.
- `test_heartbeat_without_changes`: no change → within 1 s only lines starting with `:` arrive, no `tree-changed`.
- `test_content_type`: `text/event-stream`.

`class TestIndex` additions: the page loads `/static/page.js`; `page.js` contains handlers for `htmx:beforeSwap` and `htmx:afterSwap` and a first-load scroll to the bottom.

- [ ] **Step 2: Run tests to verify they fail**

Run: `poetry run pytest tests/test_web.py -q`
Expected: FAIL, `/events` 404 and no `page.js`.

- [ ] **Step 3: Implement**

`/events`: a generator with its own connection; remember `PRAGMA data_version`, loop sleeping `POLL_SECONDS`, yield `event: tree-changed\ndata: \n\n` on change and `: heartbeat\n\n` every `HEARTBEAT_SECONDS`; close the connection when the generator is closed (`try/finally`). `page.js`: on load scroll the container to the bottom; on `htmx:beforeSwap` for the tree target store `scrollHeight - scrollTop`; on `htmx:afterSwap` restore `scrollTop = scrollHeight - stored`.

- [ ] **Step 4: Run all checks and try it**

Run: `poetry run ruff format && poetry run ruff check && poetry run pyright && poetry run pytest -q`
Expected: all clean, all PASS.
Manual: in a scratch project start `aiprojman ui`, open the page, run `aiprojman branch 1 "X"` a few times in another terminal → each goal appears within about a second; at the bottom the view stays at the bottom.

- [ ] **Step 5: Commit**

```bash
git add src/aiprojman tests
git commit -m "feat: update the goal tree live"
```
