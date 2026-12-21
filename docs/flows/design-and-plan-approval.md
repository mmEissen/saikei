# Design and plan approval

The agent attaches a design doc or plan to its branch and waits; the user reads it in the branch panel and approves it (a plan with a build mode) or sends it back with a comment. The wait returns what the user decided.

## Diagram

```mermaid
sequenceDiagram
    actor User as User (browser)
    participant Server as Server (Flask)
    participant DB as SQLite
    participant CLI as bonsai CLI
    actor Agent

    Agent->>CLI: bonsai design ID PATH (or bonsai plan ID PATH)
    CLI->>CLI: _attach: PATH must be a file in the project
    CLI->>DB: _draft(attach_document) or core.attach_document
    Note over CLI,DB: plan needs an approved design if the branch has one (DesignNotApprovedError)
    DB->>DB: state WAITING, notes.mark_seen
    Agent->>CLI: bonsai await-branch ID (background)
    CLI->>DB: notes.await_note: cursor awaiting = pid
    DB-->>Server: data_version changes
    Server-->>User: SSE tree-changed → panel shows document waiting
    alt approve
        User->>Server: POST /branches/ID/documents/{design|plan}/approve (path, build)
        Server->>DB: core.approve_document → state APPROVED (+ plan_build)
    else send back
        User->>Server: POST /threads/… or /branches/ID/threads (comment)
        Server->>DB: core.start_thread / core.reply
    end
    Server-->>User: branch panel
    loop until a decision or comment
        CLI->>DB: wait_for_commit, notes._take(events_only)
    end
    CLI->>DB: move cursor, clear awaiting
    CLI-->>Agent: "user approved the plan (build: …)" / new comment text
```

## Code Involved

### Entrypoints
- `bonsai design ID PATH` (`src/saikei/cli.py` `design`)
- `bonsai plan ID PATH` (`src/saikei/cli.py` `plan`)
- `bonsai await-branch ID` (`src/saikei/cli.py` `await_branch`)
- `POST /branches/<id>/documents/<document>/approve` (`src/saikei/web.py` `approve_document`)
- `POST /branches/<id>/threads`, `POST /threads/<id>/comments` (`src/saikei/web.py`)

### Core Functions
- `cli._attach`, `cli._draft`
- `core.attach_document`, `core.approve_document`, `core._waiting_document`
- `core.request_changes` (no caller found in `web.py`; sending back goes through a comment)
- `notes.await_note`, `notes._take`, `notes._decisions`, `notes._set_awaiting`, `notes.mark_seen`, `notes.document_seen`, `notes._documents_now`
- `db.data_version`, `db.wait_for_commit`
- `web.create_app.shown_document`
