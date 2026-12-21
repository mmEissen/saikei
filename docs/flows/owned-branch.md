# Owned branch and subagents

The user gives a branch to its session by marking it owned. From then on that session changes the branch and its descendants without asking; subagents each take a sub-tree with `bonsai status N doing` and hold it until they stop.

## Diagram

```mermaid
sequenceDiagram
    actor User as User (browser)
    participant Server as Server (Flask)
    participant DB as SQLite
    participant CLI as bonsai CLI
    actor Agent

    User->>Server: POST /branches/ID/owned (owned=true)
    Server->>DB: core.set_owned: owned, unlink descendant sessions, notes.baseline
    Server-->>User: branch panel "Saved"
    Agent->>CLI: next hook
    CLI->>DB: notes.note
    CLI-->>Agent: change line (descendant sessions: _replaced)

    Agent->>CLI: bonsai branch ID "Sub" (or move / edit / status …)
    CLI->>DB: _draft → draft_if_needed → _apply_owned
    alt inside scope and nothing outside changes
        DB->>DB: replay step, commit (one undo step)
        CLI-->>Agent: output (applied at once)
    else touches outside / own title, goal, design, plan
        CLI->>DB: draft proposal (see propose-and-accept)
    end

    Agent->>CLI: spawn subagent → bonsai status N doing
    CLI->>CLI: pre-tool hook added --agent=AID
    CLI->>DB: core.set_status(session, AID) → ownership.take_path (subagent holds N's sub-tree)
    Note over DB: other subagents get HeldByAgentError on that sub-tree
    Agent->>CLI: SubagentStop → bonsai hook subagent-stop
    CLI->>DB: core.end_agent → ownership.end_agent (sub-tree back to main thread)

    opt user takes it back
        User->>Server: POST /branches/ID/owned (owned=false)
        Server->>DB: core.set_owned: ownership.end_claims
    end
```

## Code Involved

### Entrypoints
- `POST /branches/<id>/owned` (`src/saikei/web.py` `set_owned`)
- Every drafting command (`bonsai branch`, `move`, `reparent`, `status`, `prune`, `restore`, `edit …`) (`src/saikei/cli.py`)
- `bonsai --agent=AID …` via `bonsai hook pre-tool` (`src/saikei/cli.py`)
- `bonsai hook subagent-stop` (`src/saikei/cli.py`)

### Core Functions
- `core.set_owned`, `core._descendant_ids`, `core._held_agent`
- `proposals.draft_if_needed`, `proposals._apply_owned`, `proposals.covers`, `proposals._snapshot`, `proposals._outside_kept`, `proposals._takes_claim`
- `ownership.owned_root`, `ownership.scope`, `ownership.owned_ancestor`, `ownership.owner_session`, `ownership.held_by`, `ownership.take_path`, `ownership.current`, `ownership.sync_paths`, `ownership.end_claims`, `ownership.end_agent`
- `core.set_status`, `core.end_agent`
- `notes.baseline`, `notes.note`, `notes._replaced`
