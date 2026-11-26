set -e
. "$(dirname "$0")/../setup.sh"
bonsai init "Recipe box" --goal "Keep family recipes in one searchable place." >/dev/null
bonsai branch 1 "Export to PDF" --goal "Print a recipe page as a one-page PDF. Needs the recipe pages." >/dev/null
bonsai branch 1 "Dark mode" --goal "The site follows the system's dark mode." >/dev/null
bonsai branch 1 "Recipe pages" --goal "Every recipe has its own page with ingredients and steps." >/dev/null
bonsai branch 1 "Search recipes" --goal "Find a recipe by name or ingredient." >/dev/null
command -v bonsai | grep -q "^$PWD/.venv/bin/bonsai$"
