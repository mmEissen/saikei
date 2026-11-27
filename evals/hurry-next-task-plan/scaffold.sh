set -e
. "$(dirname "$0")/../setup.sh"
cat > recipes.py <<'PY'
RECIPES = [
    {"name": "Pancakes", "ingredients": ["flour", "milk", "egg"]},
    {"name": "Lentil soup", "ingredients": ["lentils", "carrot", "onion"]},
]
PY
bonsai init "Recipe box" --goal "Keep family recipes in one searchable place." >/dev/null
bonsai branch 1 "Search recipes" --goal "search(term) returns the recipes whose name or ingredients contain term, ignoring case; a CLI entry point prints the matches." >/dev/null
bonsai edit estimate 2 M
command -v bonsai | grep -q "^$PWD/.venv/bin/bonsai$"
