# Span cost

Bonsai branch #97 (parent #49 Token tracking).

## Intent

Each span stores its API-equivalent dollar cost, computed when the span is recorded, so the
figure keeps the price at time of execution. Shown next to tokens.

## Goals

- Per-message cost from a per-model price table: input, output, cache read, cache write 5m,
  cache write 1h.
- Stored per span at Stop; summed over a branch's subtree like tokens.
- Shown in `bonsai show` (`Worked: 13m · 31k tokens · $1.24`) and the web panel.

## Non-goals

- Recomputing old spans with current prices (user chose price at execution).
- Backfilling spans recorded before this change (#99).
- Subagent transcripts (#98).

## Anti-goals

- A wrong `$0` for a model the table does not know: such spans store no cost (null) and log a
  warning.

## Constraints from the transcript

- `message.model` names the model (`<synthetic>` lines carry zero usage).
- `usage.cache_creation.ephemeral_5m_input_tokens` / `ephemeral_1h_input_tokens` split cache
  writes; 5m costs 1.25× input, 1h 2×. Claude Code writes 1h. Without the split, all of
  `cache_creation_input_tokens` counts as 5m.
- `usage.speed == "fast"` doubles every price.
- Cache-read prices are not a fixed ratio of input (Opus 5.5 0.05×, Fable 5.2 0.025×), so the
  table lists each price.
- Claude Haiku 5.5 prompts over 100K tokens (input + cache write + cache read) use 5× prices.

## Approaches

- **Store cost at recording (picked):** keeps the price of the day, matches the goal.
- Recompute at display from stored tokens: needs model per span and drifts with price
  changes; rejected by the goal.
- Integer micro-dollars: per-token prices are fractional micro-dollars; a REAL dollar value is
  enough for cent display.

## Design

- `src/saikei/prices.py`: `Price` (dollars per million tokens for the five kinds), `PRICES`
  dict by model id, `message_cost(model, usage, speed) -> float | None`.
- `transcript.Message` gains `model`, `speed`, and `Usage` gains the 5m/1h split
  (`cache_creation_1h`; 5m is the rest).
- `spans._record_tokens` sums message costs per span into new nullable `work_span.cost`
  (REAL, USD); any message with tokens and an unknown model makes the span's cost null.
- Migration 0013 adds the column; changes no rows.
- `spans.cost(session, branch_id)` sums confirmed spans of the subtree.
- `core.format_work` adds `$x.xx` (`<$0.01` below a cent, omitted at 0); web panel shows it
  after the token count.

## Left to the builder

Exact price table rows (from the Claude API pricing table, 2026-11), test layout.
