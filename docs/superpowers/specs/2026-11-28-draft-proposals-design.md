# Draft proposals: group several commands (#137)

## Intent

Since #136, every ask-first command is its own proposal, and only one can wait at a time. An agent that splits a branch into four, or captures and orders an idea, needs several changes that belong together. The user should accept or reject them as one.

## Decisions (user)

- No explicit `begin`. The first ask-first command opens a draft; its output says to finalise it with `bonsai commit`. `commit` sends the draft and waits for the answer.
- While a draft is open, every tree change joins it, including free commands (estimate, status, `edit details --append`) (thread #11).
- Approach: shared transaction (below).

## Approaches

1. **Shared transaction (chosen).** A batch mode in `db`: every `write_session` opened inside joins one outer session, its `commit` becomes a flush, and the history records one step. Dry run = replay and roll back; accept = check, replay, mark accepted, one commit. All or nothing.
2. **Copy the database for the dry run, apply operations one by one on accept.** Not all or nothing; user edits can land between operations.
3. **Row diff per operation.** Bypasses core rules; tied to the undo history that #125 removes.

## Behaviour

- **No draft, no proposal waiting:** ask-first commands open a draft; free commands apply directly, as today.
- **Draft open:** every tree-changing command (`branch`, `move`, `reparent`, `prune`, `restore`, `status`, `edit title|goal|details|estimate`) is added to it. Before it is added, the whole draft plus the new command is replayed in a dry run: an invalid command prints its error and the draft stays as it was. A draft that no longer replays (the user changed the tree) says so and names `bonsai discard`.
- **Output while drafting:** each command prints what a direct run prints. `branch` prints the id the branch will get. The first command of a draft also prints: `Added to a draft proposal. Add more changes, then run bonsai commit to send it to the user (bonsai discard drops it).`
- **`bonsai commit`:** replays the draft, takes the fingerprint in the same locked session, makes it pending and waits. Accepted: exit 0, no output. Rejected: `Rejected: REASON`, exit 1. Stale: `Not applied: the tree changed`, exit 1. Without a draft: error.
- **`bonsai discard`:** drops the draft. Without a draft: error.
- **Proposal waiting** (after commit): every tree-changing command is refused with the #136 message. Threads stay free.
- **Accept:** check pending and fingerprint, replay every operation with its stored arguments (tokens included), mark accepted, one commit, one undo step `proposal #N`. Any error → stale, nothing applied.
- **UI:** a pending proposal shows its summaries as a list in one row, with one Accept and one Reject. Drafts are not shown.

## Design

- **Model (migration 0017):** `proposal.operation` + `arguments` → `operations` (JSON list of `{"operation", "arguments"}`); `summary` → `summaries` (JSON list of strings); new status `draft`. One draft at most. The migration converts existing rows and, per AGENTS.md, deletes every row of `change` (user: cheap enough).
- **Batch mode in `db`:** `db.batch(engine, label)` opens one locked, tracked session and sets a context variable; `write_session`/`locked_session` opened inside yield that session, with `commit` turned into `flush` and no second `history.track`. The caller commits or rolls back. Replaces `db.dry_run` and `db.guarded` from #136.
- **Fingerprint:** as in #136, plus the branch id counter (`sqlite_sequence`), so the ids printed while drafting are the ids accept creates.
- **Tokens:** a token operation raising its confirmation error during the replay stores the token and is replayed with it, so later operations see its effect.
- **Outputs:** the per-operation output (new id, move clamp message) is printed while drafting, from the dry run.

## Non-goals

- Showing drafts in the UI, highlighting changes in the tree (#138).
- Skill wording (#139).
- Several drafts or per-session drafts.

## Tests

- core: draft opens on first ask-first command; second command joins; free command joins while a draft is open, applies directly otherwise; invalid command leaves the draft unchanged; branch then edit title of the new branch replays; printed id equals the created id; accept applies all in one undo step; any failing operation leaves the tree unchanged and marks stale; discard; commit without draft; tree change while waiting refused.
- cli: first-command hint, commit/discard output and exit codes.
- browser: a two-operation proposal shows both summaries; Accept applies both.
- migration: an existing accepted row converts.

## Left to the builder

- Summary wording for the new operations (estimate, status doing/done, details append).
- Panel list markup.
