# Subagent tokens

Bonsai branch #98 (parent #49 Token tracking).

## Intent

Tokens and cost of subagents count on the branch they worked for, background agents that
finish after the turn included. Today the Stop hook reads only the main transcript, so all
subagent usage is lost.

## Goals

- Each subagent's tokens and cost are added to the branch that was the focus when it was
  spawned (user picked spawn-time focus over per-message focus).
- Background agents that end after Stop, or after the focus moved, still count on that
  branch.
- Shown through the existing sums: `bonsai show` and the web panel need no change.

## Non-goals

- Subagent time: Worked stays the main agent's turn time (parallel agents would exceed wall
  clock).
- Backfilling agents that ran before this change (#99).

## Anti-goals

- Double counting: a hook firing twice, or a resumed agent, must not add the agent twice.

## Constraints

- Subagent transcripts live at `<session>/subagents/agent-<id>.jsonl`, same line format as the
  main transcript; the main transcript has no subagent assistant lines.
- Claude Code's `SubagentStop` hook fires when an agent ends (foreground or background) with
  `session_id`, `agent_id`, `agent_transcript_path` and `cwd` (verified in a real session).
  It can fire more than once for one agent.

## Approaches

- **SubagentStop hook + agent rows in `work_span` (picked):** no polling, and the existing
  sums work unchanged.
- Stop hook scans `subagents/`: a background agent that ends after Stop waits for a later
  Stop and is lost if the session ends first.
- Separate `agent_usage` table: every sum, and #99's backfill, must union two tables.

## Design

- `work_span.agent_id` (nullable text) with a unique index on `(session_id, agent_id)`,
  added by migration 0014, which changes no rows. A row with an `agent_id` is an agent span.
- New `bonsai hook subagent-stop` in `hooks.json`, run like the other hooks (silent, never
  fails).
- `spans.record_agent(session, session_id, agent_id, transcript_path)`:
  - Reads all of the agent's messages, and its spawn time `t`: the transcript's first
    timestamp (its prompt). Not the first assistant message: a background agent spawned
    at the end of a turn answers after that turn's Stop (seen in a real session).
  - Finds the session's turn span (no `agent_id`) holding `t` (`started_at <= t`, and
    `ended_at >= t` or still open; the later one on a split boundary).
  - Upserts one agent span on that span's branch: `started_at = ended_at = t` (zero
    duration), `confirmed = true`, usage and cost summed as in `_record_tokens` (shared
    helper).
  - No messages, or no span holds `t` (no focus at spawn): records nothing.
  - Known limitation: an agent of an interrupted turn is not recorded. The next prompt
    drops that turn's spans, as it drops the turn's own time and tokens.
  - Unreadable transcript: logs a warning and records nothing.
- Turn-span code ignores agent spans:
  - `start_turn`'s delete and `end_turn`'s updates only touch unconfirmed rows, and agent
    spans are confirmed.
  - `follow_focus` touches only open rows, and agent spans are closed.
  - `_record_tokens` selects unconfirmed rows only.
  - The span lookup filters on `agent_id IS NULL`.
- An agent span is confirmed at once, even if its parent turn is later interrupted and
  dropped: the tokens were spent.

## Left to the builder

- Helper shape for summing usage and cost over messages.
- Tests: foreground agent inside a turn, background agent after Stop and after the focus
  moved, a re-fire replacing the row, no focus at spawn, unreadable file.
