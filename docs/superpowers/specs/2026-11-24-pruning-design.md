# Pruning (MVP)

Goal: prune branches and leaves from the tree, from CLI and UI.

## Approaches
- **One-way soft delete (picked):** set `pruned_at`; existing read side already hides the subtree. Rows stay, so undo can hook in later.
- Reversible now (`unprune`, `list --pruned`): needs restore rules for rank/status; deferred.
- Hard delete: loses history, leaves `pruned_at` unused. Rejected.

## Design
- `core.prune_branch(engine, id, *, confirmed=None)` sets `pruned_at` on the branch only; descendants hide via the ancestor rule.
- Always needs confirmation (irreversible). Token fingerprints branch id + visible descendant ids, so a stale token fails if the subtree changed.
- Errors: not found, pruned/hidden, trunk (`TrunkPruneError`). Nothing changes on error.
- Calls (builder): done branches prunable; no status/rank changes; doing ancestors stay doing.
- CLI: `saikei prune ID [--confirm TOKEN]`, same pattern as `status`.
- Web: Prune button in panel (not trunk); `POST /branches/<id>/prune`; 409 renders confirm box (generic version of status confirm); success closes the panel, SSE redraws.
- Tests: core, CLI, web, mirroring status tests.
