# Low hanging fruit — design

Branch #107 under #54 AI Improvements: #102 Token budget test, #104 Slim session-start, #89 Text args starting with `-`. Three small, independent changes that cut agent tokens and errors.

## #102 Token budget test

**Intent:** skill text and the session-start context cannot grow unnoticed.

**Design:** a test in `tests/test_plugin.py` measures the session-start `additionalContext` and each `SKILL.md` body, estimates tokens as characters / 4, and fails above a per-item budget. Budgets are constants in the test: current size plus ~10% headroom, rounded. Raising one is a deliberate edit.

**Approaches:**
- Characters / 4 (picked): deterministic, offline, no dependency. Good enough to catch growth.
- Anthropic token-counting API (rejected): needs network and a key in tests.
- tiktoken (rejected): new dependency, and its tokenizer is not Claude's.

Build #102 after #104 so the session-start budget is set on the slim output.

## #104 Slim session-start

**Intent:** a session in a bonsai project pays little context for bonsai: today the hook injects the whole using-bonsai skill body (5.9 KB ≈ 1.5k tokens).

**Design:** `plugin.session_start_output` injects, in this order:
1. The skill's intro paragraph (the tree is the user's plan).
2. The current focus: `Current focus: #ID TITLE`, or a line that nothing is in progress. Read with `spans.focus_id`; opening the project upgrades its schema, as the other hooks already do.
3. The sections `## What you may do without asking` and `## Which skill when`, cut from `using-bonsai/SKILL.md` by heading, so the rules have one source.
4. A pointer: load `bonsai:using-bonsai` before running `bonsai` commands (it holds the concepts and command reference).

Expected size ~1.8 KB. A database that cannot be opened or read leaves out the focus line and logs the error; the hook still prints the rest and never fails.

**Approaches:**
- Sections cut from the skill by heading (picked): one source for the rules.
- Separate short text file (rejected): the permission rules would exist twice and drift.
- Pointer only (rejected): the ask-first rules must be in context even when the agent does not load the skill.

**Risk:** agents skip loading the skill and get command syntax wrong. The ask-first rules stay in context, so the failure is a CLI error, not an unasked tree change.

The test that the hook never opens the database goes; a test covers the focus line and the unreadable-database fallback.

## #89 Text args starting with `-`

**Intent:** agents pass markdown lists as TEXT without errors.

**Design:** set click's `ignore_unknown_options` on every command with a free-text positional argument: `edit title`, `edit goal`, `edit details`, `comment`, `reply`, `branch` (TITLE). Checked: `"- item"`, `-x`, `--foo`, `-1` arrive as text; `--append` still works; a misspelt option such as `--apend` next to a TEXT fails with "unexpected extra argument". One test per command.

**Approaches:**
- `ignore_unknown_options` (picked): fixes it for agents and people, no skill change.
- Document `--` in the skill (rejected): costs tokens in every session and agents still trip.
