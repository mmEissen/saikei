# Branch dragging with sub-branches (#25)

## Intent
"This whole feature should come after that other one." Holding shift while dragging a branch
moves the branch and its sub-branches together as one block of priority.

## Behaviour
- Shift-drag: the branch lands where dropped (same drop spots and clamps as a plain drag).
  All its open descendants are pulled out of their rows into rows directly above it, compacted,
  keeping their order and ties among themselves. Unrelated branches they were tied with stay
  in their rows. Done descendants never move.
- Shift + drop onto a branch (reparent) does the same around the branch's new row.
- Shift is read live: pressing or releasing it mid-drag toggles it; while held, descendants
  slide along with the dragged branch. Shift state at release decides.
- Plain drag unchanged.
- CLI: `bonsai move ... --with-children` and `bonsai reparent ... --with-children`.

## Non-goals
Changing plain-drag behaviour; moving edges along during the drag (they don't follow today).

## Approaches
- **A (picked): server-side flag.** `_place` gains `with_descendants`: lift every open
  descendant, not just those at or below the branch. `move_branch` / `reparent_branch` pass it,
  web endpoints read a form field, JS sends it, CLI flag. One request, one undo step.
- B: client sends one move per descendant. Many undo steps, races, no CLI. Rejected.
- C: plain drag = subtree, shift = alone. Contradicts the goal. Rejected.

## Builder's calls
- Flag name in form/CLI; drop on own spot with shift still sends the move (it may compact the
  block).
