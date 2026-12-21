# User edits the tree in the UI

The user changes the tree directly in the web UI (add, move, reparent, status, prune, estimate, title/goal/details, owned). Each change applies at once as one undo step, can be undone with cmd-z, refreshes every open page, and reaches the working agent through its next hook.

## Diagram

```mermaid
sequenceDiagram
    actor User as User (browser)
    participant Server as Server (Flask)
    participant DB as SQLite
    participant CLI as bonsai CLI
    actor Agent

    User->>Server: GET /branches/ID (panel)
    Server->>DB: get_branch
    Server-->>User: branch.html
    User->>Server: POST /branches/ID/{children|move|parent|status|prune|estimate|title|goal|details|owned}
    Server->>DB: require_shown_branch, core.<operation>(...)
    alt change needs confirmation (moves/demotes others)
        DB-->>Server: ConfirmationNeededError (token)
        Server-->>User: 409 confirm form (move_confirm.html / branch.html)
        User->>Server: same POST with confirm=token
        Server->>DB: core.<operation>(confirmed=token)
    end
    DB->>DB: write_session: history.track (one undo step), spans.follow_claims
    Server-->>User: save_status / branch panel
    DB-->>Server: data_version changes
    Server-->>User: SSE tree-changed → GET /tree, GET /proposals

    opt undo / redo
        User->>Server: POST /undo or /redo (cmd-z / cmd-shift-z)
        Server->>DB: core.undo / core.redo → history.run
        Server-->>User: "Undid …" / "Nothing to undo" / 422 refused
    end

    Agent->>CLI: next hook (prompt-submit / tool-done)
    CLI->>DB: notes.note(session): changes past cursor on its branch
    CLI-->>Agent: "Since your last turn the user changed #ID: …" (see agent-turn-hooks)
```

## Code Involved

### Entrypoints
- `GET /`, `GET /tree`, `GET /branches/<id>` (`src/saikei/web.py`)
- `POST /branches/<id>/children`, `/move`, `/parent`, `/status`, `/prune`, `/estimate`, `/title`, `/goal`, `/details`, `/owned` (`src/saikei/web.py`)
- `POST /undo`, `POST /redo` (`src/saikei/web.py`; keys in `src/saikei/static/page.js`)
- `GET /compost`, `POST /compost/<id>/restore` (`src/saikei/web.py`)
- `GET /events` (`src/saikei/web.py`)

### Core Functions
- `web.create_app.require_shown_branch`, `shown_selection`, `require_shown_branch_and_field`, `moved`, `stepped`, `status_line_error`, `render_context`
- `core.create_branch`, `core.move_branches`, `core._place`, `core.reparent_branches`, `core.set_status`, `core.prune_branch`, `core.restore_branch`, `core.edit_estimate`, `core.edit_title`, `core.edit_goal`, `core.edit_details`, `core.set_owned`
- `core.undo`, `core.redo`, `history.run`, `history.track`
- `core.tree_nodes`, `core.layout_nodes`, `layout.layout_tree`
- `db.write_session`, `db.locked_session`, `spans.follow_claims`
- `web._change_events`
- `notes.note`, `notes._take`, `notes._changes`
