# UI cleanup

Bonsai branch #22. MVP polish: the details panel should be lean and read naturally.

## Intent

- Remove the priority buttons (Up, Down, Tie with row above) from the details panel.
  Dragging in the tree covers reprioritising; mouse-only is accepted.
- Make children a list with "+ Add child" at its end, instead of the separate
  free-floating new sub-branch field.

## Design

```
Children  Something (#3)
          Another Thing (#5)
          + Add child
```

- Children render one per line. With no children, only "+ Add child" shows (no "–").
- Clicking "+ Add child" swaps it for the focused title field. Below the field, small
  muted hints: `<kbd>↵</kbd> edit goal · <kbd>⇧</kbd><kbd>↵</kbd> add another`
  (U+21B5, U+21E7, as macOS shows keys).
- Enter and Shift+Enter keep today's behaviour: Enter opens the new branch with its goal
  focused; Shift+Enter re-renders this panel with the field open and focused
  (`focus == 'new-child'`).
- Escape, or blur with an empty field, swaps back to "+ Add child". Blur with text keeps
  the field open, so typed text is not lost.
- Done branches show no "+ Add child" (the server rejects children of done branches).
- Remove the now-unused `/step` route, `core.step_branch`, `core.Direction`, their tests,
  and the `.move-buttons` CSS.

## Approaches

- **Chosen:** button plus hidden field in the template, toggled by a few lines in
  `page.js`; the server opens the field directly when it renders with
  `focus == 'new-child'`.
- Rejected: an htmx request fetching the field fragment. It adds a route and a round
  trip for a purely local toggle.

## Non-goals

- Keyboard reprioritising.
- Icon assets for keys.
