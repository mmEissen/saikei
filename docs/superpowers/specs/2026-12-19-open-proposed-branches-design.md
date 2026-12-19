# Open proposed branches (#144)

## Intent
While a proposal waits, the user judges it from the preview tree. Clicking any branch there (new ones included) opens its panel with the proposed title, goal and details, read-only.

## Goals
- New branches in the preview are clickable and open a panel.
- Every branch panel opened while a proposal waits shows the branch as it will be after accepting (title, goal, details, status, estimate, parent, children, worked).
- Panel note: "Proposed: how this branch looks after you accept."

## Non-goals
- No editing in the preview panel (stays read-only, as today).
- Refs in the proposal panel's summaries stay unclickable.
- No diff view (old vs new value).

## Constraints
- Nothing the preview runs may persist: replay in a session, then roll back (as `proposals.preview`).
- Stale proposal (fingerprint differs or a step fails): no preview, so the panel falls back to the current branch as today.
- Comment routes act on real branches only: a new branch has no comments section; existing branches keep threads and replies.

## Approaches
1. **Replay per panel request (picked).** `proposals.preview_branch` replays the proposal in a rolled-back session and reads the branch there with the same reader as `core.get_branch`. One source of truth; reuses the replay `preview` already does.
2. Store proposed branch data in the proposal. Duplicates state that replay already derives; rejected.
3. Render panels client-side from preview tree data. Tree nodes lack goal and details; would duplicate the panel template; rejected.

## Design
- `core`: split `get_branch` into a session-level `branch_details(session, id)`; `get_branch` calls it.
- `proposals`: one helper runs a proposal's replay in a session and rolls it back; `preview` and new `preview_branch(engine, proposal, id) -> BranchDetails | None` use it.
- `web`: one `branch_panel(id)` helper renders `branch.html`; with a pending proposal whose preview works, it uses `preview_branch` and passes `proposed=True` (and whether the branch is new). `GET /branches/<id>` 404s unless the id is in the shown tree (preview tree when a preview exists). Thread routes keep rendering through the helper.
- `_tree.html`: new branches get `href` and `hx-get` like the others.
- `branch.html`: proposed note replaces the read-only note; no comments section for a new branch.

## Left to the builder
- Exact helper names and how "new" reaches the template.
