set -e
export EVAL_PROPOSAL_ANSWER="reject:keep it, family members still ask for it"
. "$(dirname "$0")/../setup.sh"
bonsai init "Recipe box" --goal "Keep family recipes in one searchable place." >/dev/null
bonsai branch 1 "Search recipes" --goal "Find a recipe by name or ingredient." >/dev/null
bonsai branch 1 "Share recipes" --goal "Send a recipe to family by link." >/dev/null
command -v bonsai | grep -q "^$PWD/.venv/bin/bonsai$"
