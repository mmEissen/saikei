# Launch session from UI (#152)

## Why
The user starts or reaches the agent of a branch with one click, instead of typing in VS Code. Step towards #150: an agent works its branch end to end. The session also learns what the user changed on its branch, so it does not work from a stale view.

## Rules
- One button, "Open session", in the branch panel.
  - Branch has no session: link `vscode://anthropic.claude-code/open?prompt=<urlencoded "/bonsai:next-task ID">`. VS Code opens a new Claude session with the prompt filled; the user sends it. The session claims the branch when next-task sets it `doing` (#156).
  - Branch has a session: link `vscode://anthropic.claude-code/open?session=<session_id>`. VS Code focuses or resumes it.
  - Hidden: done branch without session, proposed view, compost.
- The session hears only the user's changes (thread 18):
  - the branch's title, goal, details, estimate, status;
  - new user comments in its threads;
  - children added, pruned, or with a new status.
  - Not: rank moves, the agent's own changes, undo/redo.
- Delivery: on each prompt (UserPromptSubmit) and on resume (SessionStart `resume`), the hook adds one line of context when there is something new, e.g. `Since your last turn the user changed #152: details, status; new comment in thread 18; child #160 added. Run bonsai show 152.` Then the session's cursor moves past it. Nothing new: no output.
- Sessions without a branch: no output, as today.

## Approaches
- **A (picked): derive from the record, with a per-session cursor.** The undo history (`change`, with `actor` and before/after rows, autoincrement ids) and `comment` (author, autoincrement ids) already hold every change. A new table `session_cursor(session_id PK, change_id, comment_id)`, outside the undo history like `work_span`, keeps the newest ids the session has seen. No write path changes.
- B: pending-note table written by every user write. Touches every write path; undo leaves stale notes.
- C: `claude -p --resume ID` pushes changes into an idle session. Acts without the user; out of scope.

## Builder notes
- Button: plain `<a href>` in `branch.html`; no server route. Branch view needs `session_id` (already read by `bonsai show`).
- Cursor starts at the claim: `set_status` claiming a branch writes the row at the current max ids, so changes made later in that turn are reported. A session with a claim but no row (claimed before this release): the hook creates the row at current max ids and reports nothing.
- Matching `change` rows with `actor = user`, `undone = false`, `id > cursor`:
  - `branch` row key `id = B`: report the changed columns among title, goal, details, estimate, status.
  - `branch` row whose `parent_id` (before or after) is `B`: child inserted → added; `pruned_at` set → pruned; `status` changed → new status.
- Comments: `author = user`, `id > cursor`, thread of branch `B`. Comments in a thread under `bonsai await` are also reported; harmless.
- Hooks: `prompt-submit` prints `hookSpecificOutput.additionalContext` when there is a line. `hooks.json` SessionStart matcher gains `resume`; on `resume` the hook prints only the line, not the using-bonsai intro (it is already in the context). The hook reads stdin for `session_id` and `source`.
- Migration adds `session_cursor`; changes no rows.
- Tests: core unit tests for each reported and each ignored change; hook output; browser test for both link forms.

## Non-goals
Waking an idle session, several doing branches (#151), ownership rights (#155), undo/redo notes.
