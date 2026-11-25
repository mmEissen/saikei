# Estimation — design

Branch #30 (under #55 Richer branches: more data on a branch for the AI and human to exchange information).

## Intent

Know the expected effort of a branch at a glance, while prioritising and before starting. The AI usually sets estimates, so it needs a clear guideline. Estimates are in engineer time ("how long would one engineer take to complete it"), because that matches what models are trained on. Later, time tracking (#59) and token tracking (#49) record actual effort to compare against.

## Goals

- A branch has an optional T-shirt size estimate:

  | Size | Engineer time | Pie |
  |------|---------------|-----|
  | XS   | ≪ 1 hour      | ○   |
  | S    | ~ 1 hour      | ◔   |
  | M    | ~ 1 day       | ◑   |
  | L    | ~ 1 week      | ◕   |
  | XL   | ≫ 1 week      | ●   |

- No estimate is a valid state (old branches, the trunk).
- The AI sets estimates without asking; the user can set or override them.
- Visible while scanning: tree labels and `bonsai list`.

## Non-goals

- Roll-up: sizes don't sum, so a parent has its own estimate (or none).
- Comparing estimates with actuals (comes with #59/#49).

## Approaches

- Nullable enum column on `branch` (picked): one value per branch, parseable for the label and `list`, undoable through the existing history.
- Rejected: estimate as text in details (nothing to parse for label or list); a separate table (one value per branch needs none).
- Display: pie glyphs in the UI (picked over growing dots, bars, letters: equal footprint keeps labels aligned, "how full" reads at a glance); letters in the CLI, which the AI reads and writes.

## Design

- **Model:** `Size` enum (`xs`, `s`, `m`, `l`, `xl`); `branch.estimate` nullable. Migration 0009 adds the column and changes no rows, so the undo history stays. Estimate edits are undoable like other plan edits.
- **CLI:**
  - `bonsai edit estimate ID XS|S|M|L|XL|-` (`-` clears; case-insensitive).
  - No `--estimate` on `bonsai branch`: estimates are set with the explicit command only.
  - `bonsai list`: an `EST` column (`XS`…`XL`, `-` when unset).
  - `bonsai show`: `Estimate: M (~1 day)` line, `Estimate: -` when unset.
- **UI:**
  - Label: `■ ◑ Title #id` — the pie between status square and title, everywhere the label macro is used. Unestimated: `–` in a slot of the same fixed width as the pies, so titles align. Tooltip: `M · ~1 day`.
  - Layout counts the slot in the label width, so edges keep clear of labels.
  - Panel header: `[■][◑] Title #id ×`. The pie (or `–`) is a second trigger next to the status square, built like the status dropdown (#48): `<button popovertarget aria-haspopup="menu" aria-label="Estimate: M">` opening a `popover` `role="menu"` with `menuitemradio` items `○ XS ≪1h`, `◔ S ~1h`, `◑ M ~1 day`, `◕ L ~1 week`, `● XL ≫1 week`, `– none`; current one checked. Choosing POSTs `/branches/ID/estimate` (no confirm) and the panel reloads. The status menu's placement and arrow-key JS is shared, not copied.
- **Skills:**
  - `using-bonsai`: the estimation guideline (size as one engineer doing all of it: code, tests, migration, UI, docs; the table above) and `edit estimate` in the free list.
  - `split`, `capture`: estimate each new branch (`bonsai edit estimate` after creating it).
  - `split`: XL is too big to start.
  - `next-task`: estimate the branch before starting if it has none.

## Left to the builder

Exact CSS for the slot and buttons; wording of the guideline.
