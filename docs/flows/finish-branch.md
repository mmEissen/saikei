# Finish a branch

When the work is merged or accepted, the agent runs `bonsai status ID done`. The branch must have no open sub-branches; it moves to its own row directly below the done rows. The session keeps its link to the branch, so the next branch starts in a new session.

## Diagram

```mermaid
sequenceDiagram
    actor User as User (browser)
    participant Server as Server (Flask)
    participant DB as SQLite
    participant CLI as bonsai CLI
    actor Agent

    Agent->>CLI: bonsai status ID done
    CLI->>DB: _draft → draft_if_needed(set_status done)
    alt draft open
        CLI-->>Agent: "Added to draft proposal…" (see propose-and-accept)
    else applies directly
        CLI->>DB: draft_if_needed → core.set_status(done)
        alt open children
            CLI-->>Agent: OpenChildrenError (#ids)
        else
            DB->>DB: status done, to_top: _place below lowest done row
            DB->>DB: history.track, spans.follow_claims
            CLI-->>Agent: (no output)
        end
    end
    DB-->>Server: data_version changes
    Server-->>User: SSE tree-changed → branch shown done
    Note over CLI,Agent: session stays linked (session_id kept): bonsai status OTHER doing → SessionBusyError
    Agent-->>User: "start the next branch in a new session"

    opt user finishes or reopens in the UI
        User->>Server: POST /branches/ID/status (done / todo / doing)
        Server->>DB: core.set_status (reopen: parent must be open, moves to top open row)
    end
```

## Code Involved

### Entrypoints
- `bonsai status ID done` (`src/saikei/cli.py` `status`)
- `POST /branches/<id>/status` (`src/saikei/web.py` `set_status`)
- Skill `bonsai:start-branch` step 11 (`src/saikei/claude_plugin/skills/start-branch/SKILL.md`)

### Core Functions
- `cli._draft`, `proposals.draft_if_needed`, `proposals.asks_first`
- `core.set_status`, `core.StatusChange`, `core._place`, `core._without`, `core._rows`, `core._check_claim`
- `spans.follow_claims`, `spans._target`
- `db.write_session`, `history.track`
