# Token counts per branch — design

Branch #96, under #49 Token tracking (cost and effort a branch took). Builds on time tracking (`2026-11-25-time-tracking-design.md`).

## Intent

Show how much model work a branch took. Effort = output tokens (thinking included): what the model produced, unlike input and cache counts, which mostly measure context size. Cost (#97), subagents (#98) and backfill (#99) come later and reuse what this stores.

## Goals

- Record per span the tokens of the main session's messages in that span, at `Stop`, no agent or user action needed.
- Show output tokens in `bonsai show` and the branch panel, including sub-branches, next to worked time.

## Non-goals

- Cost (#97), subagent transcripts (#98), spans recorded before this change (#99).
- Tokens in `bonsai list` or on tree labels.
- Agents other than Claude Code.

## Anti-goals

- A hook blocking, failing or printing into the conversation (same rules as time tracking).
- Counting a message twice: one API message is written as several transcript lines that repeat the same `usage`.
- Undo changing recorded tokens.

## Approaches

- **Four nullable columns on `work_span` (picked).** Same scope as the time: tokens spent in this stretch of this turn on this branch. Null = not measured, so #99 can find old spans; #97 adds a `cost` column filled in the same pass.
- Separate `token_usage` table per span and model (rejected: cost is stored at recording time, so the model is not needed later; extra table for nothing).
- Output tokens only (rejected: #97 and #99 would change the schema again).

## Design

### Model and migration

`WorkSpan` gains `input_tokens`, `cache_creation_tokens`, `cache_read_tokens`, `output_tokens`: `int | None`, default None. Migration `0012` adds the columns only; changes no rows, so `change` stays.

### Recording

`Stop` hook input has `transcript_path`. `_record_turn` passes it on to `end_turn` (`prompt-submit` ignores it).

`end_turn`, in its locked session, before confirming:
1. Close the open span (as now).
2. Read the transcript's `assistant` lines whose `timestamp` is at or after the earliest start among this session's unconfirmed spans. Dedupe by `message.id`.
3. Give each message to the unconfirmed span of this session whose `[started_at, ended_at]` holds its timestamp (UTC; transcript timestamps are ISO with `Z`). A message in no span is ignored.
4. Write each span's four sums (0 when no messages fell in it). Usage keys: `input_tokens`, `cache_creation_input_tokens`, `cache_read_input_tokens`, `output_tokens`.
5. Confirm (as now).

No `transcript_path`, a missing or unreadable file, or bad lines: spans keep null counts (bad lines skipped), time is still recorded. Errors are logged, never raised.

Transcript reading belongs in its own module (`transcript.py`): a function from path and start time to deduped messages (id, timestamp, usage). Spans stay free of file parsing.

Speed: long sessions have large transcripts. Read the whole file line by line, cheaply skipping lines that are not `"type":"assistant"` before JSON parsing; measure on the largest local transcript and only optimise (e.g. read from the end) if `Stop` gets slow.

Stop race: the transcript may not hold the last message yet when `Stop` fires. Check with a real session during the build; if it happens, decide then (short wait, or re-read).

### Totals

`spans.tokens(session, branch_id)`: output tokens summed over confirmed spans of the branch and its descendants (same subtree as `worked`; null counts as 0). Shared subtree helper with `worked`.

### Display

- `bonsai show`: `Worked: 2h 10m · 1.4M tokens`. Tokens part hidden when zero; whole value `-` when both are zero.
- Panel: same text on the worked line under the title; `title` = "Agent time and output tokens, including sub-branches". Shown when either is non-zero.
- Format: `<1k`, `Nk` (under 1M, rounded), `N.NM`.

### Docs and release

- `using-bonsai` skill: extend the `Worked:` line with output tokens.
- Bump plugin and package versions.

### Tests

- Transcript parsing: dedupe by message id, non-assistant lines skipped, bad lines skipped, start filter.
- `end_turn`: messages split across two spans by timestamp; message outside spans ignored; no transcript leaves null counts and still confirms.
- Totals over descendants, nulls as 0; `show` formatting; one browser check of the panel line.

## Left to the builder

- Function names; whether `end_turn` takes the path or the parsed messages.
- Exact token rounding.
