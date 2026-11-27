---
name: next-task
description: Use in a bonsai project when starting work, when the user says "next" or asks what to work on, or when a task is finished and the next one should begin.
---

# Next task

1. Run `bonsai list`.
2. Pick the branch:
   - A `doing` branch with no to-do or doing children: continue it. Tell the user which one.
   - Otherwise take the rank-0 to-do branch (doing parents stay doing while their children are open; they are not the work item). If the user named a branch, take that one. Tell the user which branch you picked and wait for their OK.
3. Run `bonsai show ID` and read the goal, details, and its parent's goal.
4. No estimate (`Estimate: -`)? Estimate it with `bonsai edit estimate ID SIZE` (see `bonsai:using-bonsai`). Too big to start in one go (XL), or its goal is vague? Use `bonsai:split` first and start on the first sub-branch instead.
5. Run `bonsai status ID doing`. If it refuses with a change and a token, that is expected: show the user the change and run `bonsai status ID doing --confirm TOKEN` only after their OK.
6. Work out a plan; ask about anything unclear in a thread on the branch (`bonsai comment`), not only in chat. If superpowers is available, hand the branch's title, goal, and details to `superpowers:brainstorming` as the request; the goal is the why. Always show the user the plan and wait for their OK before editing any files.
7. Do the work.
8. When the work is finished (merged or accepted by the user), run `bonsai status ID done`.
