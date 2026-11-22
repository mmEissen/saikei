# Create (branch) goal from the CLI — design

Goal (from `goals.md`): a new sub-goal can be created from the CLI. Creating from the UI is a separate goal after "Render Goals".

## Intent

Gardening starts with splitting a goal into sub-goals. With just-in-time refinement, the goal being split is usually next up, so a new sub-goal lands directly above its parent. Its exact place among siblings is set later ("Prioritise Goal").

## Approaches

- Logic in core, CLI as a thin wrapper (as everywhere).
- **Placement: directly above the parent (picked).** The lowest priority that keeps the child above its parent (`Notes.md`: a child is always above its parent). Alternative, top of the to-do goals: contradicts just-in-time splitting.
- Order of work: CLI create first, then rendering, then UI create on top of the rendered tree (agreed; a UI form before the tree would be throwaway).

## Design

- **Rename `Goal.description` → `Goal.goal`** to match the "root goal" wording in `goals.md`. Migration `0002` renames the column and keeps the data.
- **`core.create_goal(engine: sqlalchemy.Engine, parent_id: int, title: str, goal: str = "") -> int`**, returns the new id. New goal: status to do, rank directly above the parent: every goal with `rank < parent.rank` moves up one (`rank - 1`), the child gets `parent.rank - 1`. Ranks may go negative (lower = higher priority; the root starts at 0). Relative order of all other goals is unchanged.
- **Refusals** (each its own exception, clear message, nothing changed):
  - parent does not exist
  - parent is pruned
  - parent is done (a done goal has only done children; a new to-do child could not sit above its done parent and below all done goals)
  - empty or blank title. The check lives in core and also applies to `core.init_project` (fixes the deferred minor that it lived in the CLI).
- **`aiprojman branch PARENT_ID TITLE [--goal TEXT]`**: opens the project from the current folder (as `ui`), prints the new id. Refusals → exit code 1 with the message; no project → the same "run `aiprojman init` first" error as `ui`. Empty title → usage error (exit code 2).

## Non-goals

Rendering goals, creating in the UI, choosing a position among siblings, reopening done goals.

## Tests

- Child created with parent, title, goal text, status to do.
- Rank directly above the parent; relative order of all other goals unchanged.
- Each refusal, and the database unchanged afterwards.
- CLI happy path, refusals, no project.
- Migration `0002` renames the column and keeps existing data.
