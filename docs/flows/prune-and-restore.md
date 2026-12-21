# Prune and restore

A branch that is not needed goes to the compost with its sub-branches; doing branches in it become todo, and a sub-tree with a done branch is refused. The agent proposes prune and restore through a draft; the user prunes and restores directly in the UI.

## Diagram

```mermaid
sequenceDiagram
    actor User as User (browser)
    participant Server as Server (Flask)
    participant DB as SQLite
    participant CLI as bonsai CLI
    actor Agent

    Agent->>CLI: bonsai prune ID
    CLI->>DB: _draft(prune_branch) → _replay gets PruneConfirmationNeededError → token
    CLI-->>Agent: "Added to a draft proposal…"
    Agent->>CLI: bonsai commit (see propose-and-accept)
    User->>Server: POST /proposals/P/accept
    Server->>DB: core.prune_branch(confirmed=token): todo, pruned_at

    User->>Server: POST /branches/ID/prune
    Server->>DB: core.prune_branch
    DB-->>Server: PruneConfirmationNeededError (sub-branches, demoted)
    Server-->>User: 409 branch.html with confirm
    User->>Server: POST /branches/ID/prune (confirm=token)
    Server->>DB: core.prune_branch: todo, pruned_at
    Server-->>User: empty panel (closes)

    Agent->>CLI: bonsai compost
    CLI->>DB: core.compost
    CLI-->>Agent: ID / TITLE (sub-branches indented)
    User->>Server: GET /compost
    Server->>DB: core.compost, compost_layout_nodes
    Server-->>User: compost.html
    alt user restores
        User->>Server: POST /compost/ID/restore (parent)
        Server->>DB: core.restore_branch: pruned_at = NULL, reparent, _place above parent
    else agent restores
        Agent->>CLI: bonsai restore ID PARENT
        CLI->>DB: _draft(restore_branch) → draft proposal
    end
```

## Code Involved

### Entrypoints
- `bonsai prune ID` (`src/saikei/cli.py` `prune`)
- `bonsai compost` (`src/saikei/cli.py` `compost`)
- `bonsai restore ID PARENT` (`src/saikei/cli.py` `restore`)
- `POST /branches/<id>/prune` (`src/saikei/web.py` `prune`)
- `GET /compost`, `POST /compost/<id>/restore` (`src/saikei/web.py`)
- Skill `bonsai:prune` (`src/saikei/claude_plugin/skills/prune/SKILL.md`)

### Core Functions
- `cli._draft`, `proposals.draft_if_needed`, `proposals._replay`, `proposals._confirmation`
- `core.prune_branch`, `core.Prune`, `core._descendant_ids`, `core._rows`, `core._visible`
- `core.compost`, `core.compost_layout_nodes`, `core.tree_nodes`
- `core.restore_branch`, `core._place`
- `db.write_session`, `history.track`
