# Branch knows its agent session (#156)

## Why
Parallel agents (#151), reopening a branch's session from the UI (#152) and agent ownership (#155) need to know which Claude Code session works a branch. Today nothing records it: turn time goes to the global focus.

## Rules
- A branch has at most one session, for its whole life. The first Claude Code session that sets the branch `doing` claims it. The link stays after the branch is done.
- A session serves one branch. It never claims a second one. Its session ends when its branch is done or split; the next branch (or each child after a split) gets a new session.
- `bonsai status ID doing` from a session (`CLAUDE_CODE_SESSION_ID` set):
  - branch has no session and this session holds no branch: claims it;
  - branch is already this session's: no change;
  - branch has another session: refused, naming that session and `claude --resume <id>`;
  - this session already holds another branch: refused, naming that branch and saying to start a new session.
- Without a session id (web UI, plain terminal): nothing is linked, nothing refused.
- Ancestors that become doing are not claimed; only the branch named.
- Turn spans of a session that holds a branch go to that branch, not the focus; `follow_focus` leaves them there. Sessions without a branch follow the focus as today.
- `bonsai show` prints `Session: <id>` when linked.

## Approaches
- **A (picked): nullable unique column `branch.session_id`**, set in the same write as the status change. Undo/redo carry it: undoing the `doing` also removes the claim. Read directly by show and the web UI.
- B: separate table outside the undo history. Undo leaves a todo branch claimed; extra table and joins for no current need.
- C: derive from work spans. Spans follow the global focus, so wrong with parallel sessions.

## Builder notes
- `set_status` gets `session_id`; it also travels in a drafted `set_status` proposal step, checked again when applied.
- Migration adds the column; it changes no rows.
- Skill text: next-task step 5 (split, then start the first sub-branch) and step 11 (done, then next task) change to "the session ends: tell the user to start the next branch in a new session". Per AGENTS.md this wording gets a micro-test first (budget asked then).

## Non-goals
Several doing branches (#151), the UI button (#152), ownership rights (#155), closing the session process.
