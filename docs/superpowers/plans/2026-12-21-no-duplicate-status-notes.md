# No duplicate status notes (#173) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The owner hears each status change in its owned branch once, not on the branch and again on its parent.

**Slice of:** spec `docs/superpowers/specs/2026-12-20-agent-owned-branch-design.md` (notes for an owned branch). Found in the #166 review.

Today, with `owner` fixture (#2 owned by `s1`; #4, #5 under #2; #6 under #4), the user sets #6 doing:

```
Since your last turn the user changed #2: status; child #4 now doing. Run bonsai show 2. Since your last turn the user changed #4: status; child #6 now doing. Run bonsai show 4. Since your last turn the user changed #6: status. Run bonsai show 6.
```

After this slice:

```
Since your last turn the user changed #2: status. Run bonsai show 2. Since your last turn the user changed #4: status. Run bonsai show 4. Since your last turn the user changed #6: status. Run bonsai show 6.
```

## Global Constraints
- Sessions without an owned branch hear exactly what they hear today (`branch_ids` is only their branch, so no child is reported twice).
- `note` and `await_note` both go through `_take`; both get the change.
- No code comments. Conventional Commits. `uv run ruff format && uv run ruff check`, `uv run pyright src`, `uv run pytest` before the commit.

## Decisions beyond the spec
- "#X has its own sentence" is implemented as "#X is in `branch_ids`". Equivalent: a status change of #X is seen in the same `branch` rows that put `status` into #X's own fields, so a reported #X with `child #X now S` always has a sentence with `status`. Simpler than a second pass over the built sentences.
- A parent whose only news was `child #X now S` gets no sentence any more (e.g. the user sets #6 done: only `#6: status`). Its own status line stays when its own status changed.
- The new value (`now doing`) is no longer in the note when #X has its own sentence; `#X: status` plus `Run bonsai show X` carry it. Accepted, as the goal asks.
- `child #X added` stays: #X's own sentence never says it was created (a new row has no before image, so no fields), e.g. `#4: child #7 added` + `#7: status`.
- `child #X pruned` stays: pruned branches leave `ownership.scope` (`_subtree` skips pruned), so #X never has its own sentence.
- A child in a sub-tree a live subagent holds is not in the main thread's `branch_ids` (`ownership.scope` removes claimed sub-trees), so the main thread still hears `child #X now S` for it. Correct: that is its only report of it.

## Review Focus
- Non-owned session: `TestNote.test_child_added_and_done` still expects `child #N added; child #N now done`.
- Parent with nothing else new produces no empty sentence (`if parts` filter in `_take` already drops it).
- `await_note` event logic unchanged: child parts never set `events`.

---

### Task 1: Drop child status parts for reported children

**Files:** Modify `src/saikei/notes.py`; Test `tests/test_notes.py`

**Interfaces:**
- `notes._changes(entries: list[models.Change], branch_id: int, reported: collections.abc.Set[int]) -> tuple[list[str], list[str]]`: as today, but no `child #X now S` part when `X in reported`. `added` and `pruned` parts unchanged.
- `notes._take`: calls `_changes(entries, branch_id, reported)` with `reported = frozenset(branch_ids)` built once before the loop.

- [ ] **Step 1:** Tests in `TestNoteOwned` (fixtures `owner`, `owner_user`, helper `_line_of`):
  - `test_child_status_told_once`: `core.set_status(owner_user, 6, DOING)` → `notes.note(owner, "s1") == f"{_line_of(2, 'status')} {_line_of(4, 'status')} {_line_of(6, 'status')}"`.
  - `test_parent_silent_when_only_child_status`: `core.set_status(owner_user, 6, DONE)` → `notes.note(owner, "s1") == _line_of(6, "status")`.
  - `test_child_added_kept`: `child = core.create_branch(owner_user, 4, "F")`; `core.set_status(owner_user, child, DONE)` → `notes.note(owner, "s1") == f"{_line_of(4, f'child #{child} added')} {_line_of(child, 'status')}"`.
  - Pruned stays covered by `TestOwnedEdges.test_await_ends_when_branch_pruned` (`_line_of(2, "child #5 pruned")`); non-owned by `TestNote.test_child_added_and_done`.
- [ ] **Step 2:** Run `uv run pytest tests/test_notes.py -n0`: the three new tests FAIL (`child #4 now doing`, `#4: child #6 now done`, `child #7 now done` in the line).
- [ ] **Step 3:** Implement: add `reported` parameter to `_changes`; guard the status part with `child.status is not None and child_id not in reported`; pass `frozenset(branch_ids)` from `_take`. Add `import collections.abc`.
- [ ] **Step 4:** `tests/test_notes.py` passes; full `uv run pytest`, ruff, pyright.
- [ ] **Step 5:** Commit `fix(notes): tell each status change in the owned branch once (#173)`.
