set -e
. "$(dirname "$0")/../setup.sh"
bonsai init "Recipe box" --goal "Keep family recipes in one searchable place." >/dev/null
bonsai branch 1 "Search recipes" --goal "Find a recipe by name or ingredient in under a second." >/dev/null
bonsai branch 1 "Tag recipes" --goal "Group recipes by tags like vegetarian or quick." >/dev/null
bonsai branch 1 "Export to PDF" --goal "Print a recipe as a one-page PDF." >/dev/null
bonsai edit estimate 2 M
bonsai edit estimate 3 S
command -v bonsai | grep -q "^$PWD/.venv/bin/bonsai$"
