# Tree nodes as HTML Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Render tree branch nodes as positioned HTML links over an SVG edge layer, sharing label markup and style with the panel's parent/children links.

**Architecture:** `tree.svg` becomes `tree.html`: a sized `div.branch-tree` holding `<svg class="edges">` (paths only) and one absolutely positioned `<a class="ref branch">` per node. Label inner markup comes from one Jinja macro used by tree and panel. `page.js` drag/selection code moves from SVG coordinates to DOM positions.

**Tech Stack:** Flask + Jinja, htmx, vanilla JS, CSS, pytest + syrupy.

**Spec:** `docs/superpowers/specs/2026-11-24-tree-nodes-html-design.md`

## Global Constraints

- `layout.py` unchanged. Square centre stays at the layout's `(branch.x, branch.y)`; node square 9px (`layout.NODE`), root square 13px (`layout.ROOT_NODE`); 5px gap square→title; tree font 10px, root 12px/600, doing 500, done greyed.
- Node box: `padding: 1px 3px`, `border-radius: 4px`, `background: var(--panel)`, `white-space: nowrap`. Box height must stay ≤ 15px (row height).
- Keep every `data-*` attribute and its order on nodes: `data-branch-id data-row data-parent-id data-status`.
- No hover highlight in this branch (that is #45).
- Work on branch `feat/tree-nodes-html`.

## Review Focus

- Long titles near the right edge: node must not wrap (`white-space: nowrap`) and the canvas must scroll to it.
- Dragging a node must not start the browser's native link drag or select text (`draggable="false"`, `user-select: none` on `.branch-tree`).
- Enter on a focused node opens the panel exactly once (one request), Space too.
- Live tree refresh during a drag is still held until drag end; scroll anchor to bottom still holds after refresh.
- Selected branch outline survives a tree refresh (`markSelected` after swap) with the new selector.

---

### Task 1: Server renders tree as HTML

**Files:**
- Create: `src/saikei/templates/_label.html`, `src/saikei/templates/tree.html`
- Delete: `src/saikei/templates/tree.svg`, `tests/__snapshots__/test_web/TestTree.*.svg`
- Modify: `src/saikei/templates/branch.html` (macro `branch_link` uses `label`), `src/saikei/templates/index.html:20` (include `tree.html`), `src/saikei/web.py:40-43`, `src/saikei/static/page.css`, `tests/conftest.py`, `tests/test_web.py`

**Interfaces:**
- Produces: macro `label(ref)` in `_label.html` → `<span class="square n-{status}"></span>{title} <span class="id">#{id}</span>` (exactly the panel's current inner markup). Any object with `.id .title .status` works (`PlacedBranch` and panel refs).
- Produces DOM for Task 2:
  ```html
  <div class="branch-tree" style="width:Wpx;height:Hpx" role="group" aria-label="Branch tree">
    <svg class="edges" width="W" height="H" viewBox="0 0 W H" aria-hidden="true"><path class="edge" d="…"/>…</svg>
    <a class="ref branch[ root][ done]" href="#branch-ID" draggable="false" style="left:Xpx;top:Ypx"
       data-branch-id data-row data-parent-id data-status hx-get="/branches/ID" hx-target="#panel"
       aria-label="Title #ID">{{ label(branch) }}</a>
  </div>
  ```
  `left/top` = square centre; CSS `translate` (not `transform`, which Task 2 uses for dragging) shifts the box by `-(square/2 + 3px) -50%`.

- [ ] **Step 1: Create branch** `git switch -c feat/tree-nodes-html`

- [ ] **Step 2: Update tests to the new markup**

  - `conftest.py`: `svg_snapshot` → `html_snapshot`, extension `file_extension = "html"`; rename uses in `test_web.py`.
  - `TestTree.test_happy_path`: `assert response.mimetype == "text/html"`.
  - `_Texts`: collect text of `<a>` elements whose `class` contains `branch` (was `<text>`), same whitespace join; label results unchanged (`["A #2", "B #3", "C #4", "Root #1"]`).
  - `test_escapes_titles`: `'a&lt;b &amp; &#34;c&#34; <span class="id">#2</span>' in body`, `"<b" not in body`.
  - `TestBranchesAreClickable`: replace the `tabindex` count with `body.count('href="#branch-') == 4`.
  - `TestBranchLabels.test_tree`: `'<span class="square n-todo"></span>A <span class="id">#2</span></a>' in body`.
  - `TestBranchLabels.test_done`: `'class="ref branch done"' in tree` and `'<span class="square n-done"></span>C <span class="id">#4</span>' in tree`; fix `test_done_trunk` the same way if it greps `t-done`/`tspan`.
  - New `TestTree.test_nodes_not_natively_draggable`: `body.count('draggable="false"') == 4`.
  - New `TestTree.test_root_marked`: `'class="ref branch root"' in body` (root of `database` fixture is todo).

- [ ] **Step 3: Run** `uv run pytest tests/test_web.py -q` — Expected: the changed tests FAIL (old SVG markup).

- [ ] **Step 4: Implement** `_label.html`, `tree.html` (DOM above), `branch.html` `branch_link` calling `label(ref)` (panel output byte-identical), `index.html` include, `/tree` returns `flask.render_template("tree.html", …)` as `text/html` (plain `str` return). Drop `root_size`/`node_size` from `render_context` if `tree.html` no longer needs them (CSS owns sizes).

- [ ] **Step 5: CSS in `page.css`**

  - Move the tree's colour variables (already in `:root`) — delete the SVG `<style>` block with the template.
  - Lift `.ref`, `.square`, `.n-*`, `.id`, `.ref.done` rules out of the `.branch-panel` scope so tree and panel share them; panel looks unchanged. Remove `.ref:hover` underline only if #45 is in scope — **keep it** here.
  - `.branch-tree { position: relative; user-select: none; }`, `.branch-tree .edges { position: absolute; inset: 0 auto auto 0; }`, `.edge { fill: none; stroke: var(--edge-color); stroke-width: 1.2; }` (add `--edge-color: #a7b0bb` light / `#56616e` dark to `:root`).
  - `.branch-tree .branch`: `position: absolute`, box per Global Constraints, `translate: calc(-4.5px - 3px) -50%`, `line-height: 13px`; `.root`: `font-size: 12px; font-weight: 600; translate: calc(-6.5px - 3px) -50%`, square 13×13; `[data-status="doing"]`: `font-weight: 500` (root keeps 600).
  - `.branch-tree .branch.selected .square { box-shadow: 0 0 0 1.5px var(--panel), 0 0 0 3px var(--fg); }`.
  - Rewrite the drag rules at the end of `page.css` for `.branch-tree .branch[...]` (was `g.branch`); `.drop-indicator`: `position: absolute; left: 0; right: 0; background: var(--doing); opacity: .2; pointer-events: none;`.

- [ ] **Step 6: Re-baseline and run** `uv run pytest --snapshot-update -q && uv run pytest -q` — Expected: all pass; 4 new `TestTree.*.html` snapshots, old `.svg` ones removed. Read one snapshot: positions match old `rect` centres (e.g. root `left:20px;top:72.5px` for `test_happy_path`).

- [ ] **Step 7: Lint** `uv run ruff format && uv run ruff check && uv run pyright` — Expected: clean.

- [ ] **Step 8: Commit** `git add -A src tests && git commit -m "refactor: render tree nodes as HTML over an SVG edge layer"`

### Task 2: page.js on the HTML tree

**Files:**
- Modify: `src/saikei/static/page.js`, `tests/test_web.py` (string checks on the script)

**Interfaces:**
- Consumes: Task 1 DOM (`.branch-tree`, `.branch-tree .branch`, `data-*`, inline `top` = row centre in px).

- [ ] **Step 1: Failing check** — add `TestDragScript.test_uses_html_tree`: script contains `".branch-tree .branch"` and not `"g.branch"`, `"getScreenCTM"`, `"createElementNS"`. Run `uv run pytest tests/test_web.py -k DragScript -q` → FAIL.

- [ ] **Step 2: Port `page.js`**

  - All `g.branch` selectors → `.branch` (markSelected, keydown Enter/Space handler, pointerdown, treeBranches). Keep the Enter/Space handler with `preventDefault` so Enter does not also follow the link.
  - `dropSpots`: row centre = `parseFloat(branch.style.top)`.
  - `svgY(svg, clientY)` → `treeY(tree, clientY) = clientY - tree.getBoundingClientRect().top`; `drag.svg` → `drag.tree` (`g.closest(".branch-tree")`).
  - Dragging: `g.style.transform = \`translateY(${y - originY}px)\``; `endDrag` clears `style.transform`.
  - `showIndicator(tree, spot)`: a `div.drop-indicator` inserted after `.edges` (behind nodes), `top = spot.y - height/2` px, `height` 4 (gap) / 12 (tie).
  - Update header comment: no SVG for nodes.

- [ ] **Step 3: Run** `uv run pytest -q` — Expected: PASS.

- [ ] **Step 4: Check in the browser** (`uv run bonsai ui`, http://127.0.0.1:8765): click opens panel + selected outline; Tab to a node, Enter and Space open it once; drag a todo branch to a tie and to a gap, release outside to cancel, Escape cancels; no text selection or link ghost while dragging; long title near right edge stays on one line and scrolls; dark mode colours; squares sit where they did (compare with `main`).

- [ ] **Step 5: Commit** `git add src/saikei/static/page.js tests/test_web.py && git commit -m "refactor: drag and selection on the HTML tree"`
