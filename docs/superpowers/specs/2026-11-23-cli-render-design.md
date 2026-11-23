# CLI render list and render goal — design

Goals (from `goals.md`):
- CLI render list: the CLI can render a list of goals with ID in order of priority. By default only to do and doing.
- CLI render goal: the CLI can render a specific goal (passed by ID) in markdown, showing the title and the root goal.

## Intent

The agent (and the human in a terminal) needs to see what exists and what comes next, without extra context: every line of output should be understandable on its own.

## Approaches

- Data in core, text formatting in the CLI (presentation only; the UI renders the same data its own way). The only sensible split for this codebase.
- Ties shown by a renumbered rank column (picked) rather than a `=` marker: equal numbers make ties obvious without explanation.
- Rank renumbered across the goals shown (picked) rather than across all goals: the top line is always 0. Ranks describe the list on screen only; reprioritising will refer to goal IDs.
- Plain text output; JSON can be added if the agent needs it.

## Design

### `aiprojman list [--all]`

Goals ordered by priority, highest first. Default: status to do and doing; `--all` adds done. Pruned goals are never shown.

```
RANK  ID  STATUS  TITLE               PARENT
   0   7  doing   Bend around labels       4
   1   8  doing   Crossing check           4
   2   9  todo    Scroll to root           3
   2  10  todo    Zoom                     3
   3   3  doing   Tree view                1
   4   1  doing   Ship aiprojman v1        -
```

- RANK: dense rank over the shown goals, 0 = highest priority, equal stored rank = equal number.
- Ties ordered by ID.
- Columns sized to their content; PARENT is `-` for the root goal.

### `aiprojman show ID`

```
# Edge routing (#4)

Status: doing
Parent: #3 Tree view
Children: #5, #6, #7, #8

## Root goal

Leave the parent at its top edge, go up, enter the child's left edge.
```

- Parent line: `#<id> <title>`, or `-` for the root goal.
- Children line: IDs in priority order (pruned children left out), or `-` when there are none.
- Empty goal text shows `(none)` under `## Root goal`.
- Missing ID: error, exit code 1. Non-numeric ID: usage error, exit code 2. No project: the usual "run `aiprojman init` first", exit code 1.

### Core

- `core.list_goals(engine, include_done: bool = False) -> list[core.GoalView]` in priority order, ties by ID, with the renumbered rank.
- `core.get_goal(engine, goal_id) -> core.GoalDetails`: the goal, its parent's id and title, its children's ids in priority order. Raises `GoalNotFoundError`.
- Result types are plain frozen dataclasses (no ORM objects leave core).

## Non-goals

UI rendering, filtering by subtree, pruning, JSON output.

## Tests

- `list_goals`: priority order, default status filter, `--all`, pruned left out, dense rank with ties, ties ordered by ID.
- `get_goal`: parent/children details, root goal, missing ID.
- CLI: `list` table text exactly, `list --all`, `show` text exactly (with and without goal text, root, leaf), missing ID, non-numeric ID, no project.
