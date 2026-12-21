# Open a branch's session from the UI

The user clicks the session button on a branch. The server opens the branch's linked Claude Code session in VS Code; if there is none, it first starts one headless with a short "Ready for #ID" turn and links it to the branch.

## Diagram

```mermaid
sequenceDiagram
    actor User as User (browser)
    participant Server as Server (Flask)
    participant DB as SQLite
    participant CLI as bonsai CLI
    actor Agent

    User->>Server: POST /branches/ID/session
    Server->>DB: require_shown_branch, get_branch(ID).session_id
    alt no linked session
        Server->>Agent: claude -p --session-id NEW "You work on #ID … Reply only: Ready for #ID."
        Agent-->>Server: Ready for #ID
        Server->>DB: core.link_session(ID, NEW): session_id, notes.start_cursor
    end
    Server->>User: code --open-url vscode://anthropic.claude-code/open?session=S[&prompt=go]
    Server-->>User: 204 (or 422 status line on error)
    User->>Agent: types in the opened session
    Agent->>CLI: SessionStart hook: bonsai hook session-start
    CLI->>DB: plugin.session_start_output → core.session_branch
    CLI-->>Agent: context "You work on #ID TITLE" + using-bonsai pointer
    Agent->>CLI: /bonsai:start-branch ID (see start-branch)
```

## Code Involved

### Entrypoints
- `POST /branches/<id>/session` (`src/saikei/web.py` `open_session`)
- `bonsai hook session-start` (`src/saikei/cli.py` `hook_session_start`, wired in `src/saikei/claude_plugin/hooks/hooks.json`)

### Core Functions
- `web.create_app.require_shown_branch`, `web.create_app.status_line_error`
- `core.get_branch`, `core.link_session`, `core._editable_branch`
- `notes.start_cursor`, `notes.baseline`
- `plugin.session_start_output`, `plugin._branch_line`, `core.session_branch`
- `notes.note` (on `resume`: only what changed since last told)
