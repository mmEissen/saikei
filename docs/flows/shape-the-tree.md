# Agent shapes the tree

The agent plans with the user through skills: split a branch into sub-branches, capture a new idea, prioritise, and estimate. Each skill is a series of tree commands collected in one draft proposal and sent with one `bonsai commit`.

## Diagram

```mermaid
sequenceDiagram
    actor User as User (browser)
    participant Server as Server (Flask)
    participant DB as SQLite
    participant CLI as bonsai CLI
    actor Agent

    Agent->>Agent: Skill bonsai:split / capture / prioritise / estimate
    Agent->>CLI: bonsai list, bonsai show ID
    CLI->>DB: list_branches, get_branch
    CLI-->>Agent: tree context
    loop each change
        Agent->>CLI: bonsai branch PARENT "Title" --goal … / edit details / move / reparent / edit estimate
        CLI->>DB: _draft → draft_if_needed: _check whole draft + change on current tree
        CLI-->>Agent: output (e.g. new ID) + "Added to draft proposal #P (N changes)"
    end
    Agent->>CLI: bonsai commit (background)
    CLI->>DB: proposal PENDING
    DB-->>Server: data_version changes
    Server-->>User: SSE tree-changed → proposal panel + preview tree
    alt Accept
        User->>Server: POST /proposals/P/accept
        Server->>DB: replay all steps, one undo step
        CLI-->>Agent: Accepted
    else Reject with reason
        User->>Server: POST /proposals/P/reject
        CLI-->>Agent: Rejected: REASON → revise draft, commit again
    end
    opt question for the user
        Agent->>CLI: bonsai comment ID … / bonsai await THREAD (see thread-conversation)
    end
```

## Code Involved

### Entrypoints
- Skills `bonsai:split`, `bonsai:capture`, `bonsai:prioritise`, `bonsai:estimate` (`src/saikei/claude_plugin/skills/`)
- `bonsai branch`, `edit title|goal|details|estimate`, `move`, `reparent`, `commit`, `discard` (`src/saikei/cli.py`)
- `POST /proposals/<id>/accept`, `POST /proposals/<id>/reject` (`src/saikei/web.py`)

### Core Functions
- `cli._draft`, `cli.commit_`
- `proposals.draft_if_needed`, `proposals.asks_first`, `proposals._check`, `proposals._replay`, `proposals.commit`, `proposals.await_proposal`, `proposals.accept`, `proposals.reject`, `proposals.preview`
- `core.create_branch`, `core.edit_title`, `core.edit_goal`, `core.edit_details`, `core.edit_estimate`, `core.move_branch`, `core.move_branches`, `core.reparent_branches`, `core._place`
- `core.list_branches`, `core.get_branch`
