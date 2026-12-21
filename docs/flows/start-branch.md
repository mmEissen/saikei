# Start work on a branch

The agent picks a branch and runs `bonsai status ID doing`. The branch and its todo ancestors become doing, the branch is claimed for the agent's Claude Code session, and the session starts hearing about the user's changes and logging worked time on it.

## Diagram

```mermaid
sequenceDiagram
    actor User as User (browser)
    participant Server as Server (Flask)
    participant DB as SQLite
    participant CLI as bonsai CLI
    actor Agent

    Agent->>CLI: bonsai list / bonsai show ID
    CLI->>DB: list_branches / get_branch
    CLI-->>Agent: table / branch markdown
    Agent->>CLI: bonsai status ID doing
    CLI->>CLI: _holder(): CLAUDE_CODE_SESSION_ID (+ --agent)
    CLI->>DB: _draft → draft_if_needed(set_status)
    alt draft open, or doing moves/demotes branches (needs token)
        CLI-->>Agent: "Added to a draft proposal…" (see propose-and-accept)
    else applies directly
        CLI->>DB: core.set_status(..., session_id)
        alt branch inside session's owned branch
            DB->>DB: ownership.take_path (current branch, no claim)
        else
            DB->>DB: _check_claim (BranchClaimedError / SessionBusyError)
            DB->>DB: status doing, promote todo ancestors, lift above todo siblings
            DB->>DB: branch.session_id = session, notes.start_cursor, spans.claim
        end
        DB->>DB: before_commit: spans.follow_claims (move running turn span)
        CLI-->>Agent: (no output) / error
    end
    DB-->>Server: data_version changes
    Server-->>User: SSE tree-changed → GET /tree shows branch doing
```

## Code Involved

### Entrypoints
- `bonsai list` (`src/saikei/cli.py` `list_`)
- `bonsai show ID` (`src/saikei/cli.py` `show`)
- `bonsai status ID doing` (`src/saikei/cli.py` `status`)
- Skill `bonsai:start-branch` (`src/saikei/claude_plugin/skills/start-branch/SKILL.md`)

### Core Functions
- `cli._holder`, `cli._draft`
- `proposals.draft_if_needed`, `proposals.asks_first`, `proposals._apply_owned`
- `core.list_branches`, `core.get_branch`, `core.branch_details`
- `core.set_status`, `core._check_claim`, `core._place`, `core._todo_sibling_above`
- `ownership.held_by`, `ownership.scope`, `ownership.take_path`, `ownership.owner_session`
- `notes.start_cursor`, `notes.baseline`
- `spans.claim`, `spans.follow_claims`
- `db.write_session`, `db.locked_session`, `history.track`
