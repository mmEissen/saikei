# Edit goal — design

Goal (from `goals.md`): the title and the root goal can be updated in the UI and CLI.

## Intent

Fix or refine a goal in place. In the UI it should feel like editing a document: click where you want, type, and it is saved without pressing a button. The agent does the same through the CLI.

## Approaches

- **UI: always-editable fields with autosave (picked).** The title is a text field styled as the heading; the root goal is a text area. Clicking puts the cursor where you clicked (native browser behaviour); htmx saves shortly after typing stops and on leaving the field.
- Rejected: rendered text that switches to an editor on click (cursor position after the switch is unreliable); a rich-text editor such as Milkdown/TipTap (large JavaScript dependency, against the server-rendered approach).
- **Goal text is plain text (decided).** Markdown rendering is removed from the panel; text is shown as typed. Not enforced, nothing converted — the text simply isn't rendered. The `markdown` dependency is then unused and removed.
- **Core and CLI split per field (decided):** `core.edit_title` / `core.edit_goal`; `aiprojman edit title ID TEXT` / `aiprojman edit goal ID TEXT`.

## Design

### Core

- `core.edit_title(engine, goal_id, title) -> None`: title rules as for creating (not empty, single line: `EmptyTitleError` / `InvalidTitleError`).
- `core.edit_goal(engine, goal_id, goal) -> None`: any text, including empty and multiple lines.
- Both: write lock (`db.write_session`); missing goal → `GoalNotFoundError`, pruned → `GoalPrunedError`; done goals can be edited; nothing changes on a refusal.

### CLI

- `aiprojman edit title ID TEXT`, `aiprojman edit goal ID TEXT`. Silent on success. Missing/pruned goal → exit 1 with the message; invalid title → usage error (exit 2); no project → the usual "run `aiprojman init` first" (exit 1).

### UI

- Panel: title as `<input name="title">`, root goal as `<textarea name="goal">` that grows with its content; the status pill, parent and children stay as they are.
- Autosave: `POST /goals/<id>/title` and `POST /goals/<id>/goal` (form fields `title` / `goal`), triggered by htmx about 500 ms after the last keystroke and on leaving a changed field.
- A status line in the panel shows "Saving…", "Saved" or the error. An invalid title answers `422` with the message, which is shown; the field keeps what was typed; nothing is saved. htmx is configured (meta `htmx-config` `responseHandling`) to swap `422` responses.
- The tree refreshes live as usual (a title change updates its label).
- Live refresh of the panel pauses while focus is inside the panel, so incoming changes cannot overwrite typing; concurrent edits of the same goal: last save wins.
- Escape inside a field leaves the field (which saves); Escape again closes the panel. Clicking elsewhere (×, another goal) also leaves the field first, so the pending text is saved.
- Goal text is escaped by the template (Jinja autoescape); no markdown rendering.

### Security

Changes from the browser are only accepted when sent by htmx from the page itself: every non-GET request needs the `HX-Request: true` header, and if an `Origin` header is present it must match the server's own origin; otherwise `403`. A form on another website cannot set that header.

## Non-goals

Markdown rendering or preview, edit history/undo, conflict detection, editing status or parent.

## Tests

- Core: both edits; title rules; missing and pruned refused with nothing changed; done goal editable.
- CLI: both commands; exit codes; no project.
- Web: saving title and goal (`Saved`); invalid title → 422, message, nothing saved; missing/pruned → 404; missing `HX-Request` → 403; foreign `Origin` → 403; same origin accepted; panel snapshot with the fields; goal text containing `<script>` appears escaped in the text area; the `htmx-config` meta is present.
- Browser behaviour (cursor placement, autosave timing, pause while typing, Escape): manual check with the demo.
