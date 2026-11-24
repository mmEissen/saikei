# Color Scheme: Kasumi Blush (bonsai #27)

## Why
Make the app more pleasant to use with a consistent, harmonious color scheme inspired by cherry blossom in Japan. Cute and soft, with pale pink backgrounds.

## Goals
- Pale pink page, white tree and panel, rosy ink text, pastel status colors.
- Dark mode in the same palette: a pink-plum night.
- All colors in one place: CSS variables at the top of `src/saikei/static/page.css`.

## Non-goals
- Decoration (petals, brush fonts), shape changes (round squares), a theme switcher.

## Anti-goals
- Statuses hard to tell apart at 9px.
- Text that fails WCAG AA contrast (4.5:1 for small text).

## Approaches
- **Swap the CSS variable values** (picked): every color already goes through `:root` variables in `page.css`. One place, no new structure.
- Theme system or switcher: a feature nobody asked for.
- Recoloring per element: breaks the single source of color.

Palette picked in mockups: Kasumi (spring haze), made cuter with pale pink backgrounds ("Blush"), with tree and panel pure white.

## Design
Replace the variable values; add `--danger` and use it for the two hardcoded `#d1435b` (prune button, save error).

| Variable | Light | Dark |
|---|---|---|
| `--bg` | `#fbeff2` | `#1f171c` |
| `--fg` | `#4a3a40` | `#f3e4ea` |
| `--muted` | `#80646f` | `#b398a5` |
| `--faint` | `#b49aa5` | `#6f5a65` |
| `--line` | `#f5dfe5` | `#3a2b34` |
| `--panel` | `#ffffff` | `#281e25` |
| `--edge` | `#e5c3cc` | `#6a5260` |
| `--done` (leaf green) | `#86bb82` | `#a3cf9b` |
| `--todo` (indigo) | `#8a9fd8` | `#a9b8ea` |
| `--doing` (blossom pink) | `#ec86ab` | `#f4a3c0` |
| `--danger` | `#b8456a` | `#f08aa5` |

Contrast on white: `--fg` 10.7:1, `--muted` 5.3:1 (4.7:1 on `--bg`), `--danger` 5.1:1.

## Calls I made (check these)
- `--muted` and light `--danger` are darker than in the mockup (`#9a7f88` → `#80646f`, `#cf5577` → `#b8456a`) to pass AA. Same hue.
- `--faint` (ids of done branches) set to about the current scheme's low contrast, `#b49aa5`. It's meant to be faint.
- The focus border on text fields uses `--todo`, about 2.6:1 on white. That's below 3:1 for UI parts. I'm leaving it unless it looks too weak in the screenshot.
- `.superpowers/` added to `.gitignore`.

## Proof
Screenshot the UI in light and dark (scratch browser test, WebKit). Existing tests still pass.
