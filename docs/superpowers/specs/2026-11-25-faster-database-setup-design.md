# Faster database setup in tests (#82)

## Why
`make_project` is the biggest test cost: two alembic runs plus N `create_branch` per call, ~25s summed setup.

## Approaches
- **Template per branch set, copied per test (picked).** `make_project` keeps its signature; every caller gets faster.
- One fixed template for the `database` fixture only. Leaves direct `make_project` callers slow for no saving in code.

## Design
- `_template(branches)`, cached per process (xdist worker), builds the project once in a module-level temp dir.
- `make_project` copies the template's `.bonsai` folder into `folder` and returns the database path.
- The template is checkpointed (`journal_mode=DELETE`) so the file alone holds everything.
- Timestamps come from template build time, not test time; no test depends on that.

## Not here
Test bodies still run a no-op alembic upgrade on each open; skipping it at head belongs in `db.open_database`, separate branch.
