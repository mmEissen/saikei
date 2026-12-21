# Agent turn hooks

The bonsai Claude Code plugin runs `bonsai hook …` on each session event. The hooks load the bonsai context at session start, time each turn and record its tokens and cost on the session's branch, and tell the agent what the user changed on its branch since it was last told.

## Diagram

```mermaid
sequenceDiagram
    actor User as User (browser)
    participant Server as Server (Flask)
    participant DB as SQLite
    participant CLI as bonsai CLI
    actor Agent

    Agent->>CLI: SessionStart → bonsai hook session-start
    alt source resume
        CLI->>DB: notes.note(session)
    else startup / clear / compact
        CLI->>DB: plugin.session_start_output → core.session_branch
    end
    CLI-->>Agent: additionalContext (session-start.md, "You work on #ID")

    Agent->>CLI: UserPromptSubmit → bonsai hook prompt-submit
    CLI->>DB: core.start_turn → spans.start_turn (open span on branch)
    CLI->>DB: notes.note(session)
    CLI-->>Agent: "Since your last turn the user changed #ID: …"

    User->>Server: edits branch / comments (see user-edits-tree)
    Server->>DB: write

    loop each tool call
        Agent->>CLI: PreToolUse(Bash, subagent) → bonsai hook pre-tool
        CLI-->>Agent: command rewritten to bonsai --agent=ID
        Agent->>CLI: PostToolUse → bonsai hook progress (async)
        CLI->>DB: core.progress → spans.progress (tokens so far from transcript)
        Agent->>CLI: PostToolUse → bonsai hook tool-done
        CLI->>DB: notes.note(session)
        CLI-->>Agent: change line (if any)
    end

    Agent->>CLI: Stop → bonsai hook stop
    CLI->>DB: core.end_turn → spans.end_turn (close span, tokens, cost)
    Agent->>CLI: SubagentStop → bonsai hook subagent-stop
    CLI->>DB: core.end_agent, core.record_agent
    DB-->>Server: data_version changes
    Server-->>User: SSE tree-changed → "Worked: … · tokens · $" on branch
```

## Code Involved

### Entrypoints
- `src/saikei/claude_plugin/hooks/hooks.json` (SessionStart, UserPromptSubmit, PreToolUse, PostToolUse, Stop, SubagentStop)
- `bonsai hook session-start`, `prompt-submit`, `pre-tool`, `progress`, `tool-done`, `stop`, `subagent-stop` (`src/saikei/cli.py`)

### Core Functions
- `cli._run_hook`, `cli._payload`, `cli._context`, `cli._path`, `cli._BONSAI_COMMAND`
- `plugin.session_start_output`, `plugin._branch_line`, `core.session_branch`
- `core.start_turn`, `core.end_turn`, `core.progress`, `core.record_agent`, `core.end_agent`
- `spans.start_turn`, `spans.end_turn`, `spans.progress`, `spans.record_agent`, `spans._record_tokens`, `spans._measure`, `spans.follow_claims`
- `transcript.read_messages`, `transcript.started_at`, `prices` (cost per model)
- `notes.note`, `notes._take`, `notes._changes`, `notes._comments`, `notes._decisions`, `notes._replaced`
- `ownership.end_agent`
- `core.format_worked`, `core.format_tokens`, `core.format_cost`
