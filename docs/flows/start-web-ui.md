# Start the web UI

`bonsai ui` binds a local server (port 8765, or a free port if a server already answers there), prints its URL and serves the tree. In a dev checkout it reloads on code or template changes and keeps the same URL. Open pages stay live through an event stream.

## Diagram

```mermaid
sequenceDiagram
    actor User as User (browser)
    participant Server as Server (Flask)
    participant DB as SQLite
    participant CLI as bonsai CLI
    actor Agent

    Agent->>CLI: bonsai ui [--host] [--port] (background)
    CLI->>DB: _open_project (migrate), find_database
    CLI->>Server: web.bind: create_app, _listen
    alt default port answers already
        Server->>Server: _listen(host, 0): free port
    else --port given and in use
        CLI-->>Agent: PortInUseError
    end
    CLI-->>Agent: http://127.0.0.1:PORT (warning if not local host)
    CLI->>Server: web.serve(reload = core.is_dev_install())
    Note over Server: dev: reloader child serves on the parent's socket (WERKZEUG_SERVER_FD)

    User->>Server: GET /
    Server->>DB: render_context: pending proposal, preview, tree_nodes
    Server-->>User: index.html (tree + proposals)
    User->>Server: GET /events (SSE)
    Server->>DB: PRAGMA data_version
    Server-->>User: tree-changed (catch-up)
    loop every POLL_SECONDS
        Server->>DB: PRAGMA data_version
        Server-->>User: tree-changed on change, heartbeat otherwise
    end
    User->>Server: GET /tree, GET /proposals (htmx on tree-changed)
```

## Code Involved

### Entrypoints
- `bonsai ui [--host] [--port]` (`src/saikei/cli.py` `ui`)
- `GET /`, `GET /tree`, `GET /proposals`, `GET /events` (`src/saikei/web.py`)
- `src/saikei/templates/index.html` (htmx `sse-connect`, `sse:tree-changed` triggers)

### Core Functions
- `cli._open_project`, `db.find_database`
- `web.bind`, `web._listen`, `web._answers`, `web.serve`, `web.create_app`
- `web._guard_request`, `web._is_local_or_ip`, `core.is_local_host`, `core.is_dev_install`
- `web.create_app.render_context`, `web.create_app.proposal_state`
- `core.tree_nodes`, `core.layout_nodes`, `layout.layout_tree`, `proposals.pending`, `proposals.preview`
- `web._change_events`
