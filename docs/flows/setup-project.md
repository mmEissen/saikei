# Set up and open a project

`bonsai init TITLE` creates `.bonsai/` with a database holding the trunk. Every later command and the web UI find the nearest project upward from the working folder and upgrade its database to the latest schema on open.

## Diagram

```mermaid
sequenceDiagram
    actor User as User (browser)
    participant Server as Server (Flask)
    participant DB as SQLite
    participant CLI as bonsai CLI
    actor Agent

    Agent->>CLI: bonsai init "Title" [--goal …]
    CLI->>CLI: core.init_project: _require_title, refuse if .bonsai/bonsai.db exists
    CLI->>DB: build .bonsai/bonsai.db.init-PID (open_database, migrate, trunk row)
    CLI->>DB: journal_mode=DELETE, os.link into place, remove temp files
    CLI-->>Agent: "Created …/.bonsai/bonsai.db" (or ProjectExistsError)

    Agent->>CLI: any later bonsai command
    CLI->>CLI: _open_project → core.open_project → db.find_database (walk up)
    CLI->>DB: db.open_database: pragmas, WAL, alembic upgrade head, actor AGENT
    alt no project
        CLI-->>Agent: "… run `bonsai init` first"
    end
    Server->>DB: create_app: db.open_database(actor USER)
```

## Code Involved

### Entrypoints
- `bonsai init TITLE [--goal]` (`src/saikei/cli.py` `init`)
- Every other command via `_open_project` (`src/saikei/cli.py`)
- `create_app` (`src/saikei/web.py`)

### Core Functions
- `core.init_project`, `core._require_title`, `core.open_project`
- `cli._open_project`
- `db.find_database`, `db.open_database`, `db._set_pragmas`, `db._enable_wal`, `db.alembic_config`
- `history.actor_option`
- `src/saikei/migrations/` (alembic revisions)
