# Threads between agent and user

The agent asks the user a question in a thread on a branch and waits in the background for the reply; the user answers in the branch panel. The user can also start a thread, which the agent hears about through its hooks.

## Diagram

```mermaid
sequenceDiagram
    actor User as User (browser)
    participant Server as Server (Flask)
    participant DB as SQLite
    participant CLI as bonsai CLI
    actor Agent

    Agent->>CLI: bonsai comment ID "question"
    CLI->>DB: core.start_thread (thread + agent comment, no undo step)
    CLI-->>Agent: THREAD id
    Agent->>CLI: bonsai await THREAD (background)
    CLI->>DB: core.await_reply: awaiting_pid = pid
    DB-->>Server: data_version changes
    Server-->>User: SSE tree-changed → panel shows thread, agent waiting
    loop until user reply
        CLI->>DB: wait_for_commit, _new_replies
    end
    User->>Server: POST /threads/THREAD/comments (text)
    Server->>DB: core.reply (user comment)
    Server-->>User: branch panel
    DB-->>CLI: _new_replies finds user comments
    CLI->>DB: clear awaiting_pid
    CLI-->>Agent: reply text
    Agent->>CLI: bonsai reply THREAD "answer"
    CLI->>DB: core.reply (agent comment)

    opt user starts a thread
        User->>Server: POST /branches/ID/threads (text)
        Server->>DB: core.start_thread
        Agent->>CLI: next hook (prompt-submit / tool-done)
        CLI->>DB: notes.note → new comments past cursor
        CLI-->>Agent: "… new comment on #ID: …"
    end
```

## Code Involved

### Entrypoints
- `bonsai comment ID TEXT` (`src/saikei/cli.py` `comment`)
- `bonsai reply THREAD TEXT` (`src/saikei/cli.py` `reply`)
- `bonsai await THREAD` (`src/saikei/cli.py` `await_`)
- `POST /branches/<id>/threads` (`src/saikei/web.py` `start_thread`)
- `POST /threads/<id>/comments` (`src/saikei/web.py` `reply`)
- Skill `bonsai:comment` (`src/saikei/claude_plugin/skills/comment/SKILL.md`)

### Core Functions
- `core.start_thread`, `core.reply`, `core._add_comment`, `core._require_comment`, `core._editable_branch`
- `core.await_reply`, `core._new_replies`, `core.thread_branch`
- `core._threads`, `core._comment_view`, `core._awaiting`
- `db.data_version`, `db.wait_for_commit`, `db.locked_session`
- `cli._exit_on_sigterm`
- `notes.note`, `notes._comments`
