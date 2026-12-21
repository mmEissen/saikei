# Skill gaps

Each flow in `docs/flows/` compared with the skills in `src/saikei/claude_plugin/skills/` and `src/saikei/claude_plugin/hooks/session-start.md`, then checked by an independent review against superpowers `writing-skills`.

A gap is real only if an agent fails without the wording. Before a wording change, micro-test it in `evals/micro/` against a `without` arm (AGENTS.md). Put each fix in the skill loaded at the moment of the failure, as a conditional on something the agent sees (command output, a `bonsai show` field).

> **Note from momo:** I start work only through the UI (session button → "go"), never `/bonsai:start-branch ID` by hand. The UI's headless turn (`web.py:332`) tells the agent to run `/bonsai:start-branch ID`, so the skill still runs, but steps 1–2 (list, pick a branch) are unused in that flow. Steps 3–11 matter: `core.link_session` does not set the branch doing, so step 6 is still needed. Consequences:
> - Gap 1 (parent branch) happens when the session button is clicked on a parent (#188). Test it with the UI's prompt, not the slash command: suggest the first `todo` child and wait; on an owned parent, offer to run the children with subagents (gap 2).
> - Possible simplification: shrink steps 1–2 to one line ("Without an ID, suggest the `todo` branch with rank 0 and wait.") and focus the skill on working the given branch. `evals/micro/start-branch-no-id.yaml` tests the no-ID path and would go with it.

## High

1. **Start a parent branch** (`start-branch.md`): `bonsai:start-branch` has no step for a branch with children. Seen on #188: `Goal: (none)`, four children. Step 5 ("goal not clear → split") then sends the agent to split a branch that is already split. Fix in step 3 or 5: "If `bonsai show` lists open children, suggest the first `todo` child and wait for agreement." Eval: benchmark `start-parent-branch`.
2. **Start-branch contradicts owned branches** (`owned-branch.md`): steps 5 and 11 say "this session ends", but `bonsai:using-bonsai` "Owned branches" tells the session to carry on with subagents on the sub-branches. #188 is this case. Fix in start-branch: "If `bonsai show` prints `Owned: yes`, continue with the sub-branches (see Owned branches)." Micro-test with the `owned-split-applies` prompt.
3. **Design or plan sent back** (`design-and-plan-approval.md`): step 9 waits for `changes requested`, which can never arrive: #161 removed the request-changes button, and `core.request_changes` has no caller outside tests. The user sends back with a comment; `await-branch` then returns `new comment in thread N. Run bonsai show ID.` Fix in step 9: "On a new comment, read the thread, revise, attach again." Update the `guidance` in `evals/micro/design-approval-in-ui.yaml` in the same change. Dead code: #189.

## Medium

4. **Plan build mode** (`design-and-plan-approval.md`): `await-branch` returns `plan approved: inline|subagents`; no skill maps it. `superpowers:writing-plans` asks for the execution mode in chat, which the UI already answered. Tested wording exists in `evals/micro/design-approval-in-ui.yaml` (phrasing `short`): "Build inline or with subagents, as approved." Use it; no skill names.
5. **Change notes from hooks** (`agent-turn-hooks.md`, `user-edits-tree.md`): the note names fields only (`status`, `goal`, …), and ends with `Run bonsai show ID.` The remaining gap is judgement: own branch done or pruned → stop; goal or details changed → check the plan. Run the micro control first.
6. **Design or plan joins an open draft** (`design-and-plan-approval.md`, `propose-and-accept.md`): with a draft open, `bonsai design` / `bonsai plan` goes into it, the document is not attached, and `await-branch` waits forever. The hint is only on stderr. Fix in step 9, same wording as step 6: "If it goes into a draft proposal, run `bonsai commit` first."

## Low

7. **Parent done after its last child** (`finish-branch.md`): start-branch step 11 does not ask whether the parent is done too (prune step 4 does). Conflicts with the `finish-marks-done` grader `leaves-others`. Not a gap: `OpenChildrenError` itself; `hurry-done-open-child` passes 3/3 without wording.
8. **Done joins an open draft** (`finish-branch.md`): step 11 `bonsai status ID done` has no commit line; the session-start rule covers it in general.
9. **Claim errors** (`start-branch.md`): the error texts say what to do (`SessionBusyError`: start a new session; `BranchClaimedError`: `claude --resume S`). Risk: the agent resumes itself instead of telling the user. Micro-test before adding wording.
10. **Commands list** (`design-and-plan-approval.md`): `design`, `plan`, `await-branch` are named in start-branch step 9 at the moment of use. Adding them to always-loaded `bonsai:using-bonsai` works against #134.
11. **Interrupted commit** (`propose-and-accept.md`): the next drafting command prints `Added to draft proposal #P …` and the hint names `bonsai discard`. CLI covers it.
12. **Plan approval in chat** (`design-and-plan-approval.md`): `design-approval-in-ui` tests "approve in the web UI, not the chat" for the design; the plan and build-mode half has no micro case.
13. **Restore** (`prune-and-restore.md`): one sentence in `bonsai:prune`, no steps. Command list and session-start commit rule cover it.
14. **Web UI** (`start-web-ui.md`): no skill says when to run `bonsai ui`. Without a running UI every `commit` and `await-branch` waits forever. Tracked as #158.

## No action

- `setup-project.md`: the error says "run `bonsai init` first".
- `open-session-from-ui.md`: "Ready for #ID", then `bonsai:start-branch ID`.
- `shape-the-tree.md`: `bonsai:split`, `bonsai:capture`, `bonsai:prioritise`, `bonsai:estimate`.
- `thread-conversation.md`: `bonsai:comment`.
