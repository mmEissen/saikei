# Compost trees (#69)

Goal: render the compost like the main tree, with edges.

## Approaches
- **One small tree per entry, stacked newest first (picked):** keeps the prune order visible; each entry laid out alone.
- One combined tree under a "Compost" pseudo-root: rows by priority fight newest-first order and mix entries. Rejected.
- Root size as a layout flag: extra parameter for no gain. Rejected.

## Design
- `layout.PlacedBranch.is_root` means "no parent" (`parent_id is None`), not "parent not among the nodes". Main tree unchanged (only the trunk has no parent). Compost entry roots keep their old `parent_id`: laid out as roots, drawn at normal size.
- `core.CompostNode` gains `rank` (the rank at prune time); `core.compost_layout_nodes(entry) -> list[layout.Node]` flattens an entry.
- Tree markup becomes a macro shared by `tree.html` and `compost.html`. In the compost the container class is `compost-tree` and labels `compost-branch` (never `.branch-tree .branch`: the main-tree drag code selects those).
- Entries stack with a thin gap; a wide tree scrolls sideways in the panel.
- Drag: unchanged, any label onto the main tree.
