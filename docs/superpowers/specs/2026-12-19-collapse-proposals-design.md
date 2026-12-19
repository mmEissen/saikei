# Proposal panel collapses (#145)

## Intent
The proposal bar above the tree takes less space, so the focus stays on the tree. The preview tree already marks each change.

## Goals
- Each proposal shows one row by default: "N change(s)", Accept, Reason, Reject.
- Clicking the row opens the legend and the change list.
- An opened proposal stays open when a live reload re-renders the bar.

## Non-goals
- No remembered open state across page loads.

## Approaches
1. **Native `<details>`/`<summary>` around legend and list (picked).** Keyboard and screen reader support for free; Accept stays one click.
2. Hide the whole bar behind a button. Accept moves one click further away; rejected.
3. Fixed max-height with scroll. Still large; rejected.

## Design
- `proposals.html`: `<details class="proposal-changes">` with `<summary>` "N change(s)", legend and list inside.
- `page.css`: summary on the first grid row, Accept / Reason / Reject beside it; details spans the grid when open.
- `page.js`: before a GET swap of `#proposals`, note which proposal ids are open; after it, reopen them.
