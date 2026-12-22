---
name: comment
description: Use in a bonsai project when the user must make a decision, when a point is not clear, when a note about a branch is important, or when `bonsai show` shows threads.
---

# Comment

A thread is a conversation between you and the user on a branch. Threads contain questions, answers, and notes, in markdown. Threads are not part of the plan. Undo does not change threads. You cannot edit or delete a thread.

## Commands

```
bonsai comment ID <<'EOF'  # start a thread on branch ID, show the thread ID
TEXT
EOF
bonsai reply THREAD <<'EOF'  # add a comment to a thread
TEXT
EOF
bonsai await THREAD  # wait for the reply of the user, then show it
bonsai show ID       # show the threads of a branch
```

You do not have to ask the user before you use these commands.

## Ask a question

1. If the user must make a decision, or a point is not clear, run `bonsai comment ID`. Use the branch that the question is about.
2. Put one question in each thread.
3. Write full sentences in this order: the question, the options as a numbered list, your recommendation and the reason.
4. In the chat, tell the user that you asked a question. Tell the user the branch.
5. Continue with the work that does not need the answer.
6. If you cannot continue without the answer, run `bonsai await THREAD` with `run_in_background`.
   - `bonsai await` has no timeout. A foreground Bash command stops after 10 minutes.
   - While the command runs, the user sees a dot on the branch.
7. When the command shows the reply, continue.

## Read and reply

- `bonsai show ID` shows the threads of a branch.
- The user can start threads for you. When you start work on a branch, read its threads.
- To answer, run `bonsai reply THREAD` in the same thread. Do not start a new thread.
- If a reply changes the plan, add the decision to the branch details with `bonsai edit details ID TEXT --append`. Then the decision is not only in the thread.
