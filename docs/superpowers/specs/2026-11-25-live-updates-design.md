# Live token updates (#100)

## Intent

Watch a branch's tokens, cost and time grow while the agent works, not only when its turn
ends. Today a turn's spans count only after the Stop hook, which also is the only point
tokens are read from the transcript.

## Goals and non-goals

- Goal: time, output tokens and cost of a running turn update after each tool call, in
  `bonsai show` and the web UI (which already redraws on every commit via `/events`).
- Non-goal: live numbers for running subagents; they still update at SubagentStop.
- Non-goal: exact numbers mid-turn. Stop still measures the whole turn.

## Approaches

- **A. Progress hook (picked).** An async `PostToolUse` hook re-measures the running turn
  and commits; the existing SSE pushes it to the UI. One place computes, every reader sees
  it.
- B. Compute on read: store the transcript path on the span, parse it in every reader. The
  web UI would need its own polling, logic spreads over web, CLI and spans.
- C. Web-only timer: CLI stays stale, needs background threads.

## Design

- New column `work_span.measured_until` (nullable datetime): until when an unconfirmed
  span's time and tokens are measured. Migration 0015 adds it; no rows change.
- `bonsai hook progress` on `PostToolUse`, `"async": true` so it never delays the agent.
  It measures the session's unconfirmed spans like Stop does (same message-to-span
  assignment, `_record_tokens`), with the open span's window ending now, and sets the open
  span's `measured_until` to now. It touches only unconfirmed spans, so a late async run
  after Stop changes nothing.
- Totals (`spans.worked`, `output_tokens`, `cost`) count unconfirmed spans too. An
  unconfirmed span's time is `coalesce(ended_at, measured_until) - started_at`, 0 if both
  are null. Time never grows by itself, so an abandoned session's span stays bounded.
- Interrupted turns count (user: discarded work is still work and spending). The next
  `start_turn` of the session no longer deletes the unconfirmed spans: it sets
  `ended_at = coalesce(ended_at, measured_until)`, deletes spans still without an end
  (never measured), and confirms the rest. Agents spawned in an interrupted turn are then
  credited too.
- `end_turn` is unchanged: it closes and measures the whole turn as before.

## Left to the builder

- Tests: progress fills tokens and `measured_until` mid-turn; totals include a running
  turn; progress after Stop changes nothing; interrupted turn kept at `measured_until`,
  never-measured open span dropped; hook wiring in `hooks.json`.
- Update docstrings that say interrupted turns are dropped (`WorkSpan`, `start_turn`,
  `record_agent`) and the "Worked" text in the using-bonsai skill if it mentions Stop.
