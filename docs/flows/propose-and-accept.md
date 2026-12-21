# Propose and accept a tree change

An agent runs a structural `bonsai` command (e.g. `bonsai branch`); the change goes into a draft proposal instead of applying. `bonsai commit` sends the draft and blocks until the user accepts or rejects it in the web UI, which then applies it as one undo step.

## Diagram

```mermaid
sequenceDiagram
    actor User as User (browser)
    participant Server as Server (Flask)
    participant DB as SQLite
    participant CLI as bonsai CLI
    actor Agent

    Agent->>CLI: bonsai branch 1 "Title"
    CLI->>CLI: _draft → draft_if_needed(step)
    alt change inside session's owned branch
        CLI->>DB: _apply_owned (applies at once)
    else asks first, or a draft is open
        CLI->>DB: _check: replay draft + step in savepoints, roll back
        CLI->>DB: insert/update proposal (status DRAFT, fingerprint)
        CLI-->>Agent: "Added to a draft proposal…"
    else no draft, no OK needed
        CLI->>DB: draft_if_needed applies it via OPERATIONS (Applied)
    end

    Agent->>CLI: bonsai commit (background)
    CLI->>DB: commit(): _check draft, status PENDING, fingerprint, waiting_pid
    CLI->>DB: await_proposal() (polls data_version)

    DB-->>Server: data_version changes
    Server-->>User: SSE tree-changed (/events)
    User->>Server: GET /proposals (htmx)
    Server->>DB: pending(), preview()
    Server-->>User: proposal panel with summaries + preview tree

    alt Accept
        User->>Server: POST /proposals/ID/accept
        Server->>DB: accept()
        alt fingerprint matches and replay succeeds
            Server->>DB: replay steps in one batch, status ACCEPTED
        else tree changed or step fails
            Server->>DB: status STALE
            Server-->>User: 409 "Not applied: the tree changed…"
        end
    else Reject
        User->>Server: POST /proposals/ID/reject (reason)
        Server->>DB: reject(): status REJECTED, reason
    end

    DB-->>CLI: await_proposal sees non-PENDING status
    CLI-->>Agent: "Accepted" / "Rejected: REASON" / "Not applied: the tree changed"
    Note over CLI,DB: SIGTERM or Ctrl-C while PENDING → _back_to_draft<br/>(DRAFT again, or WITHDRAWN if a new draft exists)
```

## Code Involved

### Entrypoints
- `bonsai branch`, `move`, `reparent`, `status`, `prune`, `restore`, `edit …`, `design`, `plan` — every command that calls `_draft` (`src/saikei/cli.py`)
- `bonsai commit` (`src/saikei/cli.py` `commit_`)
- `bonsai discard` (`src/saikei/cli.py` `discard`)
- `GET /events` — SSE `tree-changed` stream (`src/saikei/web.py`)
- `GET /proposals` — proposal panel (`src/saikei/web.py` `proposal_list`)
- `POST /proposals/<id>/accept` (`src/saikei/web.py` `accept_proposal`)
- `POST /proposals/<id>/reject` (`src/saikei/web.py` `reject_proposal`)

### Core Functions
- `cli._draft`, `cli._holder`, `cli._exit_on_sigterm`
- `proposals.draft_if_needed`
- `proposals.asks_first`
- `proposals._apply_owned`, `proposals.covers`
- `proposals._check`, `proposals._replay`, `proposals._confirmation`
- `proposals.fingerprint`
- `proposals._current_draft`, `proposals._refuse_while_waiting`
- `proposals.commit`
- `proposals.await_proposal`, `proposals._back_to_draft`
- `proposals.accept`, `proposals.reject`, `proposals._finish`
- `proposals.discard`
- `proposals.pending`, `proposals.preview`
- `db.batch`, `db.locked_session`, `db.data_version`, `db.wait_for_commit`
- `web._change_events`, `web.create_app.proposal_state`, `web.create_app.proposal_panel`
- `templates/index.html` (htmx `sse:tree-changed` triggers), `templates/proposals.html` (Accept/Reject forms)
