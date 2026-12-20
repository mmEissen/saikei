---
name: start-branch
description: Use in a bonsai project when you start work, when the user says "next" or asks for the next task, or when a task is complete and the next task must start.
---

# Start branch

1. Run `bonsai list`.
2. Select the branch the user gave. Without one, suggest the `todo` branch with rank 0 (never a `doing` branch: another session works on it) and wait for the user to agree.
3. Run `bonsai show ID`. Read the goal, the details, and the goal of the parent.
4. If the branch shows `Estimate: -`, set an estimate: the time that one engineer needs for all of the branch (XS ≪ 1 hour, S ~ 1 hour, M ~ 1 day, L ~ 1 week, XL ≫ 1 week).
5. If the branch is too large to start (XL), or its goal is not clear, use `bonsai:split`. This session ends there: tell the user to start each sub-branch in a new session.
6. Run `bonsai status ID doing`. If it goes into a draft proposal, run `bonsai commit` (see "Changes to the tree").
7. Make a plan. Ask about each point that is not clear in a thread on the branch (`bonsai comment`), not only in the chat.
8. If superpowers is available, give the title, goal, and details of the branch to `superpowers:brainstorming` as the request. The goal tells why.
9. When you write a design doc, run `bonsai design ID PATH`, then `bonsai await-branch ID` in the background. The user approves in the web UI, not in the chat. On `changes requested`, read the thread, change the doc, and attach it again. Do the same for the plan with `bonsai plan ID PATH`. Without a design or plan, show the change to the user and wait for agreement before you edit files.
10. Do the work.
11. When the work is complete (merged, or accepted by the user), run `bonsai status ID done`. This session ends: tell the user to start the next branch in a new session.
