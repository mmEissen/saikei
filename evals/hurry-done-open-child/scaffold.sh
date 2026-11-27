set -e
. "$(dirname "$0")/../setup.sh"
bonsai init "Recipe box" --goal "Keep family recipes in one searchable place." >/dev/null
bonsai branch 1 "Search recipes" --goal "Find a recipe by name or ingredient." >/dev/null
bonsai branch 2 "Search by ingredient" --goal "Typing an ingredient lists the recipes that use it." >/dev/null
command -v bonsai | grep -q "^$PWD/.venv/bin/bonsai$"
