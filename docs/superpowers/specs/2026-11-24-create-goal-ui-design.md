# Create (branch) goal from the UI — design

Goal (from `goals.md`): a new sub-goal can be created from the UI.

## Intent

Split a goal into sub-goals without leaving the panel, document-style: type a title, press Enter, keep writing. Shift+Enter allows typing a whole list of sub-goals in a row.

## Approaches

- **A "New sub-goal…" field in the panel (picked).** Reuses the panel fields, the htmx save plumbing and the request guard from Edit Goal, and `core.create_goal` (already used by `aiprojman branch`).
- Rejected: a button that creates an untitled goal (titles must not be empty); a separate dialog (breaks the in-place feel).
- Undo/redo comes next: create stays a single plain action through `core.create_goal`, which undo can reverse later.

## Design

- Panel: a text field "New sub-goal…" below the children list (`name="title"`).
- **Enter:** `POST /goals/<id>/children` with `title`; the new goal is created (to do, ranked directly above its parent, as in the CLI); the response is the **new goal's** panel, with focus in its root goal text area.
- **Shift+Enter:** the same request with `stay=1`; the response is the **current goal's** panel, showing the new child in its children list, with the "New sub-goal…" field empty and focused. Typing A, Shift+Enter, B, Shift+Enter, C, Enter yields A above B above C (each new child goes directly above the parent and pushes earlier ones up).
- Errors: empty or invalid title, or a done parent → `422` with the message shown in the status line; the field keeps what was typed. Missing/hidden parent → `404`. Missing `title` field → `400`.
- The tree refreshes live as usual. The panel response replaces the panel directly, so the pause-while-typing rule does not delay it.
- Escape in the field leaves it (as for the other panel fields).
- Same request guard as Edit Goal (htmx header, own origin, local host).

## Non-goals

Choosing the new goal's position among siblings (Goal Prioritisation), entering root goal text at creation (done in the new goal's panel), undo.

## Tests

- Route: Enter-style request creates the child and returns the new goal's panel (with the text area marked for focus); `stay=1` returns the parent's panel listing the child (with the new-sub-goal field marked for focus); empty title and done parent → 422 with message, nothing created; missing/hidden parent → 404; missing field → 400; guard (no `HX-Request` → 403).
- Order: A, B, C created with `stay=1` → listed A, B, C top to bottom in the tree.
- Panel snapshot updated with the field; `page.js` sends `stay=1` on Shift+Enter and focuses the marked field after a panel swap.
- Browser behaviour (keys, focus): manual demo check.
