# Remove tied ranking (#87)

## Intent
Simpler ranking: every visible branch has its own row, so the order reads top to bottom with nothing undefined. Ties were less useful than expected. Also settles #56 (child order under tied parents was undefined).

## Goals
- No way to create a tie: `bonsai move --tie` and the web "drop onto a row" spot are gone.
- Visible branches that still share a rank are split once, in today's order (rank, then id).
- Code that exists only for ties goes: `Placement.TIE`, the `tie` path in `_place`, tie forks in `layout.py`, the "into the row of" proposal label, "tied" wording in docstrings and help.

## Non-goals
- No unique constraint on `branch.rank`: hidden (pruned, under pruned) branches keep their stale ranks, as today.
- No change to how rows are numbered or clamped otherwise.

## Constraints
- The data change is an alembic migration (next rev 0019). It changes rows, so it deletes every row of `change` (undo history).
- A stored proposal or draft holding a `tie` move must not crash: replay fails it like any invalid step.

## Approaches
1. **Remove ties everywhere + migration (picked).** One coherent cut; invariant holds in data and code.
2. Keep ties in core, only hide them in CLI/UI. Leaves dead code and old ties in data; rejected.
3. Break ties lazily at read time (sort by id). Leaves `rank` meaning "maybe tied"; rejected.

## Left to the builder
- Exact migration SQL (renumber visible branches by (rank, id); visibility as `core._visible` defines it, or renumber all branches by (rank, id) if that keeps hidden ones harmless).
- How a replayed `tie` step fails (unknown placement → ReplayError).
