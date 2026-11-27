---
name: comment
description: Use in a bonsai project when a decision or unclear point is the user's to settle, when you have a note worth keeping on a branch, or when `bonsai show` lists threads - explains how to ask, reply, and wait for answers in branch threads.
---

# Comment

Threads are conversations between you and the user on a branch, in markdown: questions, answers, notes. Not part of the plan: undo never touches them, and they cannot be edited or deleted.

## Commands

```
bonsai comment ID TEXT    # start a thread on branch ID; prints the thread id
bonsai reply THREAD TEXT  # add a comment to a thread
bonsai await THREAD       # block until the user replies, print the reply
bonsai show ID            # read a branch's threads
```

All free: no OK needed.

## Asking

1. Decision is the user's, or something is unclear: `bonsai comment ID "QUESTION"` on the branch it concerns. One question per thread. Say what you would pick and why.
2. Tell the user in chat that you asked, and on which branch.
3. Keep working on what does not depend on the answer.
4. Need the answer to go on: run `bonsai await THREAD` with `run_in_background` (it never times out; foreground Bash dies after 10 minutes). The user sees a dot on the branch while it runs. Continue when it prints the reply.

## Reading and replying

- `bonsai show ID` lists threads. The user may start threads for you: read them when you pick up a branch.
- Answer in the same thread with `bonsai reply THREAD "TEXT"`, not a new thread.
- A reply that changes the plan: append the decision to the branch details (`bonsai edit details ID TEXT --append`), so it does not live only in the thread.
