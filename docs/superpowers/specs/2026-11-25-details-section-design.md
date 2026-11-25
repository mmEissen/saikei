# Details section — design

Branch #31 (under #55 Richer branches: more data on a branch for the AI and human to exchange information).

## Intent

A branch gets a second text field, **Details**: context that expands on the goal (design notes, decisions, links to the spec and plan). The goal stays the short "why"; details hold everything else, so the two are clearly separated. Details are markdown, and links to repo documents must open those documents in the editor (the user works in the VS Code integrated browser).

## Goals

- Store, edit and show details per branch in CLI and UI.
- UI shows details as rendered markdown; text can be selected without entering edit mode.
- Repo-relative links (`docs/superpowers/specs/x.md`) open the file in VS Code; `http(s)` links open normally.
- The AI reads details through `bonsai show` and writes them through the CLI.

## Non-goals

- Structured sub-fields (context / spec): set aside. A heading convention in the skill can come later.
- Markdown rendering of the goal.
- Line numbers or anchors in repo links (`x.md#L42` opens `x.md`; the fragment is dropped).
- A fallback viewer when the `code` CLI is missing (an error is shown instead).
- Setting details on `bonsai branch` / `bonsai init` (use `bonsai edit details` after).

## Anti-goals

- Raw HTML in details reaching the page (injection into the local UI).
- A link route that opens arbitrary files on disk, or that another website can trigger.

## Approaches

- **Rendered markdown with ✎ button (picked).** Rendered on the server; an ✎ button switches to a textarea. Selecting text in the rendered view never enters edit mode.
- Textarea plus a list of the links found in it (rejected: text stays raw; long design notes read badly).
- Same as picked, plus goal rendered too (rejected: out of scope).
- Link targets, tested in the VS Code integrated browser: `vscode://file/…` links, `file://` links and GitHub URLs do nothing or fail; a file served by the local server opens in the browser, not the editor. **The server running `code <file>` opens it in the current VS Code window (picked).**
- Split into "context" and "spec" fields (set aside; specs already live in `docs/superpowers/specs/`).

## Design

### Model and migration

- `Branch.details: str`, default `""`, non-null (`server_default=""` so existing rows get it).
- Migration `0006` adds the column. It changes no rows, so the undo history (`change`) stays. Builder checks that undo/redo of changes recorded before the migration (images without `details`) still replays correctly.

### Core

- `core.BranchDetails` gains `details: str`; `get_branch` fills it.
- `core.edit_details(engine, branch_id, details) -> None`: any text, including empty and multi-line. Same rules as `edit_goal`: `db.write_session(engine, f"details #{branch_id}")`, `_editable_branch` (missing → `BranchNotFoundError`, pruned → `BranchPrunedError`), done branches editable. Undo works through the existing history.

### CLI

- `bonsai edit details ID TEXT [--append]`: like `edit goal`. Silent on success; missing/pruned → exit 1 with the message. `--append` adds TEXT after the existing details, separated by a blank line (just TEXT when details are empty), in one write session (`core.edit_details(..., append=True)` or a separate `core.append_details`, builder's call). It exists so the AI can add without rewriting.
- `bonsai show ID`: after `## Goal`, a `## Details` section with the text, **only when details are not empty** (my call: most branches have none; keeps output short for the AI).
- `edit` group help: "Change a branch's title, goal or details text."

### Web: panel

- Below the Goal section, a **Details** section:
  - Heading `Details` with an ✎ button (`aria-label="Edit details"`).
  - Rendered markdown when not empty; when empty, only the heading and ✎ (my call: no placeholder text).
  - ✎ replaces the rendered view with a `<textarea class="details-field" name="details">` holding the raw text, focused with the cursor at the end, growing with content like the goal field.
  - Autosave as goal: `POST /branches/<id>/details` (field `details`), same `autosave` trigger, status line in `#save-status`.
  - Leaving the textarea (blur, or Escape which leaves the field) saves and returns to the rendered view with the new text. Live panel refresh stays paused while focus is in the panel (existing rule).
- Selecting text in the rendered view does nothing special; only ✎ enters edit mode.

### Web: rendering

- Rendered on the server with **`markdown-it-py`** (new dependency), CommonMark preset with `html` off: raw HTML in the text is escaped, not passed through. Exposed to templates as a Jinja filter (e.g. `details | markdown`) in `web.py`.
- Link rewriting (markdown-it renderer rule for `link_open`):
  - `http://`, `https://`, `mailto:`: kept, plus `target="_blank" rel="noopener"`.
  - Relative path (no scheme, not starting with `/` or `#`): becomes `<a href="PATH" hx-post="/open" hx-vals='{"path": "PATH"}' hx-swap="none">`, path with fragment and query removed. htmx sends it with `HX-Request`, so it passes the existing request guard. `hx-swap="none"` keeps the panel; errors show in the status line (see below).
  - Anything else (`javascript:`, `file:`, absolute paths): link rendered as plain text (markdown-it's `validateLink` already blocks `javascript:`; builder drops the rest).

### Web: open route

- `POST /open`, form field `path`.
- Project root = the folder holding `.bonsai/` (parent of the database's folder).
- Resolve `root / path`; refuse with `404` unless it is inside the root (after resolving symlinks and `..`) and is a file.
- Run `code <absolute path>` (`subprocess.run`, argument list, no shell, short timeout). Success → `204`.
- `code` not on `PATH`, or non-zero exit → `422` with message ("VS Code `code` command not found" / its stderr), rendered into `#save-status` like other errors (builder picks how htmx swaps the error there; existing 422 handling via `responseHandling` applies).
- CSRF: the existing guard (non-GET needs `HX-Request` and matching `Origin`) covers this route; GET is not accepted.

### Skill docs

- `using-bonsai/SKILL.md`: add `bonsai edit details ID TEXT [--append]` to commands; `bonsai edit details --append` goes in "free" (the user decided: the AI may append details freely), `bonsai edit details` without `--append` (rewriting) in "Ask the user first" with title/goal; concept line: goal = why, details = context and links (repo-relative paths, e.g. `docs/superpowers/specs/…`).

## Tests

- Core: `edit_details` sets text, refuses missing/pruned, undo restores the old text.
- CLI: `edit details`, `edit details --append` (empty and non-empty details), `show` with and without details.
- Migration: an existing database upgrades; details default empty.
- Web: rendering escapes raw HTML; relative link gets `hx-post="/open"`; `http` link gets `target="_blank"`.
- Open route: path outside root / missing → 404; GET → 405; without `HX-Request` → 403; success calls `code` (subprocess faked) → 204; `code` missing → 422.
- Browser: ✎ shows textarea with raw text; typing + blur saves and shows rendered markdown; selecting rendered text does not open the editor; clicking a repo link posts to `/open` (route faked or `code` stubbed).

## Left to the builder

- Exact markup/CSS of the Details section and ✎ button (match the panel's existing style).
- How the panel switches between rendered view and textarea (client-side toggle in `page.js` vs. re-fetching the panel with a focus value, as `focus='goal-text'` does).
- How `code` is stubbed in tests.
