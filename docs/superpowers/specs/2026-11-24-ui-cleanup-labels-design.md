# UI cleanup: labels and prune button

Bonsai branch #22, second round. The panel should read like the tree: same label style,
same status squares; prune sits with the status buttons.

## Design

- **Label style, everywhere (tree, panel links, panel title):** title in the text colour,
  then `#id` in muted grey, no brackets: `Something #3`. Done branches: title muted grey,
  id a fainter grey (`--faint`: light `#9aa2ad`, dark `#646d78`; ~2.6:1, accepted for a
  secondary detail on finished work).
- **Tree:** label becomes `Title #id`, the id in a `<tspan>`. Layout widths use the new
  label (two characters shorter). Root size and doing weight stay.
- **Panel title:** title field plus `#id`, as now but in the label style: done → title
  muted, id faint. Size unchanged.
- **Parent and children in the panel:** look like tree branches: 10px font, 9px square in
  the status colour (`rx` 2), title, `#id`.
- **Prune:** in the status-button row, same pill, red border and text (`#d1435b`):
  `✂ prune`. Still opens the confirm box; not shown for the trunk.
- **Data:** `core.BranchRef` gets `status`; `BranchDetails.parent_id` / `parent_title`
  become `parent: BranchRef | None`. `layout.PlacedBranch` gets `title`. `bonsai show`
  output unchanged.

## Approaches

- **Chosen:** carry status/title in the existing data types and render in templates.
- Rejected: an extra `parent_status` field next to `parent_id` / `parent_title`. Three
  loose fields for one reference; `BranchRef` already models it.
