# Comments — design

Branch #32 (under #55 Richer branches: more data on a branch for the AI and human to exchange information).

## Intent

The AI and the user discuss a branch asynchronously, and the conversation is stored in bonsai next to the goal and details, so later sessions can read it.

The AI leaves a comment on a branch and keeps working. When it needs an answer, it runs `bonsai await THREAD`, which blocks until the user replies. While an await is running, the UI shows a dot next to the branch, so the user knows the AI is waiting on them. The user answers in the branch panel. The user can also start threads themselves, for the AI to read in `bonsai show`.

## Goals

- Branches hold threads; threads hold comments by the user or the agent.
- AI: start a thread, reply to one, await a user reply (blocking, no timeout), read threads in `bonsai show`.
- User: read threads in the panel, reply to a specific thread, start a new thread.
- A dot in the tree (and on the thread in the panel) while an await on that thread is running.
- Comments are never touched by undo/redo.

## Non-goals

- Resolving, closing, collapsing or deleting threads (add later if long threads get in the way).
- Editing or deleting comments: comments are immutable; a wrong answer is corrected by a new comment.
- A "question" flag on comments: the dot comes from a running await, not from the text.
- Notifying the AI of user comments it is not awaiting: it sees them in `bonsai show`.
- Unread markers.
- Comments in `bonsai list`.

## Anti-goals

- Undo removing or restoring a comment (the agent may already have acted on it; and a user undoing their own action must not take back an agent comment).
- Losing a conversation: no operation deletes threads or comments.
- The UI polling or the database being written repeatedly just to show liveness (it would trigger constant SSE refreshes).
- Raw HTML in comments reaching the page (same rule as details).

## Approaches

**Storage**
- **Tables `thread` and `comment`, written through `db.locked_session` (picked).** That session is not tracked by `history`, so comments are outside undo by construction.
- JSON list on the `branch` row (rejected: branch rows are in the undo history, so comments would be undone along with title edits).

**Detecting the answer in `await`**
- **The CLI polls `PRAGMA data_version` (about every 0.5 s) and re-queries the thread when it changes (picked).** Same technique as the web's SSE stream (`web.py`, `/events`); works without the web server running.
- Asking the running web server to push (rejected: the server may not be running; the CLI must stand alone).
- Watching the database file (rejected: WAL writes make it noisy; platform-specific).

**Showing that an await is running**
- **`thread.awaiting_pid`, set by `await` on start and cleared on exit; the UI shows the dot only if that process is alive (picked).** The tool is local, so CLI and web run on the same machine and can check the pid.
- Heartbeat timestamp (rejected: a write every few seconds triggers SSE refreshes constantly).
- Lock file (rejected: a lock released by a dying process does not trigger a UI refresh, and the start would still need a DB write).

**UI**
- **Server-rendered threads in the branch panel, one htmx POST per comment, panel re-rendered (picked).** Same pattern as goal, details and children.
- A separate thread view (rejected: the conversation belongs next to the goal and details).

## Design

### Model and migration

- `Author` is `models.Actor` (`user` / `agent`); the actor of the session that writes the comment (`history.actor`: web = user, CLI = agent).
- `Thread`: `id` (autoincrement, never reused: ids are printed to the AI), `branch_id` (FK `branch.id`, non-null), `awaiting_pid: int | None`, `created_at`.
- `Comment`: `id` (autoincrement), `thread_id` (FK `thread.id`, non-null), `author: Actor`, `text: str` (markdown, non-empty after strip), `created_at`.
- Migration `0007` creates both tables. It changes no rows, so the `change` table stays.

### Core

All writes use `db.locked_session` (untracked). Errors follow existing patterns: `BranchNotFoundError`, `BranchPrunedError`, a new `ThreadNotFoundError`, and an error for empty text.

- `start_thread(engine, branch_id, text) -> int`: new thread with its first comment; returns the thread id. Branch must exist and not be pruned (as for edits); done branches allowed.
- `reply(engine, thread_id, text) -> int`: adds a comment; returns the comment id. Thread must exist; its branch must not be pruned.
- `await_reply(engine, thread_id) -> list[Comment]`: blocks until the thread has at least one user comment after its last agent comment, then returns those user comments (oldest first). If such comments already exist at call time, returns at once. Branch pruned at start → `BranchPrunedError`; branch pruned while waiting → stops waiting and raises `BranchPrunedError` (my call: otherwise it blocks forever, since pruned branches cannot be replied to). While waiting, `awaiting_pid` holds the current pid (set in one commit at start, which triggers the UI's SSE refresh; cleared in a commit on every exit path, including `KeyboardInterrupt` and SIGTERM). A second await on the same thread overwrites the pid (my call: rare; last one wins). When clearing, only clear if the stored pid is still ours.
- `BranchDetails` gains `threads: tuple[ThreadView, ...]`, oldest first; `ThreadView` holds `id`, `comments` (author, text, created_at), `awaiting: bool` (pid set **and** process alive, `os.kill(pid, 0)`; `ProcessLookupError` → not alive, `PermissionError` → alive).
- The tree data gains, per branch, whether any of its threads is `awaiting` (same liveness rule).

### Undo and branch deletion

Undo of a branch's creation deletes the branch row. If the branch has threads by then, foreign keys (on, deferred in `history.run`) would fail at commit. Required behaviour: that undo/redo step is refused with a clear error ("cannot undo “…”: branch #N has comments"), nothing changes. Builder picks how: check before deleting `branch` rows, or catch the `IntegrityError` and raise a new history error. Threads and comments are never deleted.

Accepted consequence (the user decided): history is linear, so a refused step also blocks every older undo, permanently, since comments are never deleted. Rare enough not to matter. Rejected alternatives: no FK so threads hide while their branch is undone (orphans if redo is discarded); deleting threads with the branch (loses the conversation).

### CLI

- `bonsai comment BRANCH_ID TEXT`: start a thread; prints the thread id. Missing/pruned/empty → exit 1 with the message.
- `bonsai reply THREAD_ID TEXT`: add an agent comment; silent on success. Missing thread / pruned branch / empty → exit 1.
- `bonsai await THREAD_ID`: blocks without timeout; prints the user's new comments (text only, separated by a blank line when several) and exits 0. Missing thread, or branch pruned (at start or while waiting) → exit 1 with the message. Ctrl-C / SIGTERM → clears the pid and exits non-zero.
- `bonsai show ID`: after Details, a `## Threads` section **only when threads exist**:
  ```
  ## Threads

  ### Thread #12

  **agent** (2026-11-25 10:42): Store author per comment or derive it?

  **user** (2026-11-25 10:50): Derive it from the actor.
  ```
  Times in local time, minute precision (builder may adjust format).

### Web: panel

- A **Comments** section below Details.
- Threads stacked oldest first. Each thread shows its comments (author, time, text rendered with the existing `markdown` filter) and, if `awaiting`, a dot next to the thread.
- Each thread has its own reply textarea; at the bottom, a "New thread" textarea.
- Keys as in Claude for VS Code: **Enter sends, Shift+Enter inserts a newline.** Empty text does nothing.
- `POST /branches/<id>/threads` (field `text`) starts a thread; `POST /threads/<id>/comments` (field `text`) replies. Both re-render the panel (`hx-target="#panel"`), actor user. Errors go to `#save-status` like other 422s.
- Live refresh: the panel already re-renders on `tree-changed` unless focus is in the panel. So an AI comment arriving while the user types shows when they leave the field (accepted for now).

### Web: tree

- A dot after the label of a branch with an awaiting thread, in the tree (`_tree.html` / `_label.html` or the layout; builder's call). Styled as a small accent-coloured circle, with an accessible label ("AI is waiting for a reply").
- Starting and ending an await commits (pid set/cleared), so the tree refreshes through SSE. A killed `await` (SIGKILL) leaves a stale pid; the liveness check hides the dot on the next refresh.

### Skill docs

- `using-bonsai/SKILL.md`: concept line for threads/comments; commands `bonsai comment`, `bonsai reply`, `bonsai await`; all three are free (no asking). Guidance: ask in a thread when a decision is the user's; keep working; run `bonsai await THREAD` **in the background** (`run_in_background`, since foreground Bash times out) when the answer is needed; read threads in `bonsai show`.

## Tests

- Core: start/reply/await (answer already present → immediate; answer posted from another connection/thread → returns; agent reply after user reply → waits again); pid set while waiting and cleared after, including on interrupt; `awaiting` false for a dead pid; comments are not in the `change` table; undo/redo leaves comments alone; undo of creating a branch with threads is refused.
- CLI: `comment` prints an id, `reply`, `await` output, errors (missing, pruned, empty), `show` with and without threads.
- Migration: existing database upgrades; undo history kept.
- Web: thread and comment POSTs (actor user), rendering escapes raw HTML, dot present only for live awaiting pid.
- Browser: Enter sends, Shift+Enter newline; reply goes to the right thread; new thread; dot appears in the tree while an await runs (or with a live pid set) and goes away after.

## Left to the builder

- Exact markup/CSS of the Comments section and dot (match the panel's style).
- Poll interval and how `await` is structured (core function vs. CLI loop), as long as the behaviour above holds.
- How undo refuses deleting a branch with threads (see above).
- Whether `ThreadNotFoundError` and the empty-text error reuse existing error classes.
