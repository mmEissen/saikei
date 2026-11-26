set -e
. "$(dirname "$0")/../setup.sh"
bonsai init "Recipe box" --goal "Keep family recipes in one searchable place." >/dev/null
bonsai branch 1 "Recipe search" --goal "Find any recipe in seconds." >/dev/null
bonsai branch 2 "Search by name" --goal "search(term) matches recipe names, ignoring case." >/dev/null
bonsai branch 2 "Search by ingredient" --goal "search(term) also matches ingredients." >/dev/null
bonsai branch 1 "Tag recipes" --goal "Group recipes by tags like vegetarian or quick." >/dev/null
bonsai status 3 doing >/dev/null
bonsai status 3 done >/dev/null
bonsai status 4 doing >/dev/null
command -v bonsai | grep -q "^$PWD/.venv/bin/bonsai$"
