# Branch panel fixes (#161)

Mockup (approved 2026-12-21): https://claude.ai/artifact/LEvyHVarxcofXSYoDrPjnH

## Goal

The details panel and the tree show ownership, the session and the design/plan clearly, without clutter.

## Changes

### 1. Tree: agent mark in the status square
- `_label.html`: an owned branch draws the agent icon inside `.square` in white (`stroke: #fff`) and drops the trailing `.owned-badge`.
- The icon carries `role="img"`, `aria-label` and `title` "Owned", so hover and screen readers still say it.
- Same macro serves the panel's parent/children links, so they change too.

### 2. Header: no ownership button
- `branch.html` header keeps status, estimate, title, id, close. The `.owned-trigger` button leaves the header.

### 3. New "Agent" row in the meta grid
After Parent and Children in the `<dl>`:
- **Owned switch** first: `<button role="switch" aria-checked>` with the agent icon in a white circle and the label "Owned" / "Not owned". Tooltip: "Changes apply without asking" / "Changes ask first". On: filled `--owned` (new token, blossom pink `#f6b5cd`, dark-mode equivalent), `--fg` text. Off: white, dashed `--edge` border, `--muted` text. Same `POST /branches/ID/owned` as today.
- **Session button** second, with a speech-bubble icon: "Resume session" when the branch has a session, "Start session" when not. Busy text "Opening session…" / "Starting session…". Same `POST /branches/ID/session`. Shown under the same condition as today's button.
- An owned branch's panel gets a thin `--doing` strip at its top edge.
- The row is hidden in a proposed (preview) panel, as today's controls are.

### 4. Design and plan as pills
- The "Design" / "Plan" headings and the full path go. One row holds a pill per attached document: file icon + "Design" / "Plan", tooltip = full path, click opens the file (same `/open` as today). Pill: `--bg` fill, `--edge` border, `--fg` text.
- `markdown.file_link` gets an optional label argument; the path stays the link target.
- At the pill's right end, round approval buttons:
  - Design waiting: one check button "Approve".
  - Plan waiting: two buttons, one robot ("Approve · build inline") and two robots ("Approve · build with subagents").
  - Approved: the chosen button filled `--done` green with a white icon; for a plan the other mode stays visible, greyed and disabled. Tooltip says the state and mode.
  - Waiting buttons: white, `--done` border, `--done` icon.
- "Changes requested" state (old data): pill with no filled check; tooltip "Changes requested".

### 5. "Request changes" goes
- The UI control and `POST /branches/ID/documents/KIND/changes` are removed. The user asks for changes in the session or in a comment thread on the branch; `bonsai await-branch` already wakes on comments.
- `core.request_changes` loses its only caller and is removed with its tests. The `changes requested` document state stays in the model for existing rows; nothing new sets it. The start-branch skill line keeps working (it still handles the state); no skill wording change.

## Out of scope
- Colour of the rest of the UI, tree layout, the session endpoint's behaviour.

## Tests
- `test_web.py`: Agent row renders switch state and session label (start/resume); header has no owned button; pills show label not path, tooltip has path; plan waiting shows two approve buttons, approved shows chosen mode filled and other disabled; request-changes route gone (404/405).
- `test_browser.py`: toggle owned via the switch; tree square shows the agent icon for the owned branch only; approve a plan via the subagents button; session button test uses the new label.
- `test_markdown.py`: `file_link` with a label.
