# Launch session from UI (#152)

## Why
The user starts or reaches the agent of a branch with one click, instead of typing in VS Code. Step towards #150: an agent works its branch end to end. The session also learns what the user changed on its branch, so it does not work from a stale view.

## Rules
- One button, "Open session", in the branch panel. Hidden: done branch without session, proposed view, compost.
- Branch has no session: the click starts one.
  1. The server picks a UUID and runs `claude -p --session-id UUID PROMPT` headless in the project root. PROMPT: `You work on branch #ID. Use no tools now. When the user writes next, start with /bonsai:next-task ID. Reply only: Ready for #ID.` The SessionStart hook runs before it as usual. It runs with `CLAUDE_CODE_ENTRYPOINT=claude-vscode`: the VS Code extension refuses to open a session recorded as `sdk-cli`. No tool runs, so nothing needs approval (~5 s).
  2. The server links the branch to the UUID, whatever its status.
  3. The server opens `vscode://anthropic.claude-code/open?session=UUID&prompt=go` with `code --open-url` (a page in VS Code's own browser cannot open `vscode://` links itself). VS Code shows the session with "Ready for #ID" and "go" in the input box; the user sends it and the agent runs next-task with the user's normal permissions.
  - While it runs, the button shows "Starting session…". On failure (`claude` not found, non-zero exit, timeout) the status line shows the error and nothing is linked.
- Branch has a session: the click opens `vscode://anthropic.claude-code/open?session=<session_id>` at once, input box empty.
- Claim on `doing` (#156) stays for sessions started by hand. A launched session that sets its branch `doing` changes nothing: the branch is already its own.
- The session hears only the user's changes (thread 18):
  - the branch's title, goal, details, estimate, status;
  - new user comments in its threads;
  - children added, pruned, or with a new status.
  - Not: rank moves, the agent's own changes, undo/redo.
- Delivery: on each prompt (UserPromptSubmit) and on resume (SessionStart `resume`), the hook adds one line of context when there is something new, e.g. `Since your last turn the user changed #152: details, status; new comment in thread 18; child #160 added. Run bonsai show 152.` Then the session's cursor moves past it. Nothing new: no output.
- Sessions without a branch: no output, as today.

## Approaches
Starting the session:
- **A (picked): headless first turn without tools, then open.** The branch is linked from the click, independent of the agent setting `doing`. Spike (2026-12-19): `claude -p --session-id` took ~6 s for a trivial prompt; `?session=UUID` opened it in VS Code with its history; `?session=UUID&prompt=go` also fills the input box; a headless run sees the SessionStart context; a headless `bonsai list` is refused ("requires approval"), so the first turn runs no tools. Needs `claude` on PATH and a valid sign-in.
- A': headless first turn runs next-task itself. Needs allow rules for `bonsai` in an unattended run, tens of seconds, more tokens.
- B: open `vscode://…/open?prompt=…` and claim when the agent sets `doing`. No wait, no server process; the link depends on the agent following next-task, and a second click before that starts a second session.

Telling the session about changes:
- **A (picked): derive from the record, with a per-session cursor.** The undo history (`change`, with `actor` and before/after rows, autoincrement ids) and `comment` (author, autoincrement ids) already hold every change. A new table `session_cursor(session_id PK, change_id, comment_id)`, outside the undo history like `work_span`, keeps the newest ids the session has seen. No write path changes.
- B: pending-note table written by every user write. Touches every write path; undo leaves stale notes.
- C: `claude -p --resume ID` pushes changes into an idle session. Acts without the user; out of scope.

## Builder notes
- Route `POST /branches/<id>/session`: returns the `vscode://` URL; the page navigates to it. Runs the headless turn only when the branch has no session; only that first open carries `&prompt=go`.
- The link is a tracked write ("start session for #ID", actor user): undo restores whole rows and refuses on a mismatch, so an untracked write to `branch` would break undo of earlier entries. Undoing it unlinks the branch; the next click starts a new session.
- Headless run first, link second. If the branch got a session meanwhile (double click), link nothing and open the existing session; the new one stays unused.
- Timeout 60 s, as a guard against a hung `claude`.
- The cursor row is written with the link (and with a claim on `doing`) at the current max ids. A linked session with no row (linked before this release): the hook creates the row at current max ids and reports nothing.
- Matching `change` rows with `actor = user`, `undone = false`, `id > cursor`:
  - `branch` row key `id = B`: report the changed columns among title, goal, details, estimate, status.
  - `branch` row whose `parent_id` (before or after) is `B`: child inserted → added; `pruned_at` set → pruned; `status` changed → new status.
  - The link entry itself changes only `session_id`: not reported.
- Comments: `author = user`, `id > cursor`, thread of branch `B`. Comments in a thread under `bonsai await` are also reported; harmless.
- Hooks: `prompt-submit` prints `hookSpecificOutput.additionalContext` when there is a line. `hooks.json` SessionStart matcher gains `resume`; on `resume` the hook prints only the line, not the using-bonsai intro (already in the context). The hook reads stdin for `session_id` and `source`.
- Migration adds `session_cursor`; changes no rows.
- Tests: core unit tests for the link and for each reported and each ignored change; hook output; web test with a fake `claude` runner; browser test for the button in both states.

## Non-goals
Waking an idle session, several doing branches (#151), ownership rights (#155), undo/redo notes.
