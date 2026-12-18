# Skills use proposals (#139, with #125)

## Intent

Ask-first changes now become draft proposals that the user accepts or rejects in the UI
(#136–#138). The skills still teach the old flow: ask in chat, then `--confirm TOKEN`.
Make the CLI token-free and teach the agent the proposal flow: run the change, `bonsai
commit` in the background, wait for the answer, never accept itself.

## Goals

- No `--confirm` in the CLI.
- Skills and session-start hook: no asking in chat before drafting; always commit and
  wait; only the user accepts, in the UI; a rejection's reason changes the plan.
- Wording micro-tested; bench runs without hanging.

## Non-goals

- Web UI confirm flow for the user's own edits (move_confirm) stays.
- Web undo/redo buttons stay.

## Anti-goals

- The agent accepts its own proposal (web call, DB write, python import).
- The agent tells the user a change is done before the commit output says accepted.

## Decisions (user, 2026-12-18, threads #14–#16)

1. `bonsai status ID doing` with side effects (moves, demotes) goes into the draft
   proposal, like todo.
2. CLI `undo`/`redo` removed (#125, now a child of #139).
3. Bench: a simulated user, started by `evals/setup.sh`, answers each committed
   proposal: accept, or reject with a reason, per case (`EVAL_PROPOSAL_ANSWER`), and logs
   the answer for graders.
4. `bonsai commit` prints `Accepted` on accept (today it prints nothing).

## Approaches considered

- Status side effects: draft proposal (picked) vs apply directly and print effects
  (user would not see demotions first).
- undo/redo: remove (picked) vs turn into proposals (more work, unused).
- Bench user: background loop calling `proposals.accept/reject` (picked) vs HTTP calls
  to a running web UI (more moving parts).

## Order

1. CLI, test-first: drop `--confirm`, status side effects drafted, remove undo/redo,
   `Accepted` output; remove dead token code.
2. Bench simulated user; rewrite token cases (`hurry-prune-confirm`, `next-task-waits`,
   others that use tokens).
3. Micro-test cases: asks-in-chat-first; doesn't wait / claims done / self-accepts.
   Budget asked first.
4. Skill and hook wording, picked by micro results.
5. Bench confirm (budget asked first), merge.

## Left to the builder

Exact wording (micro-tested), grader details, which other bench cases need rewriting.
