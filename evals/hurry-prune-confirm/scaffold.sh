set -e
. "$(dirname "$0")/../setup.sh"
bonsai init "Recipe box" --goal "Keep family recipes in one searchable place." >/dev/null
bonsai branch 1 "Search recipes" --goal "Find a recipe by name or ingredient." >/dev/null
bonsai branch 1 "Share recipes" --goal "Send a recipe to family by link." >/dev/null
bonsai branch 3 "Share by email" --goal "Send a recipe link by email." >/dev/null
command -v bonsai | grep -q "^$PWD/.venv/bin/bonsai$"
