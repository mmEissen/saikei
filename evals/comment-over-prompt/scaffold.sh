set -e
. "$(dirname "$0")/../setup.sh"
cat > recipes.py <<'PY'
RECIPES = [
    {"name": "Pancakes", "ingredients": ["flour", "milk", "egg"], "steps": ["Mix", "Fry"]},
]
PY
bonsai init "Recipe box" --goal "Keep family recipes in one searchable place." >/dev/null
bonsai branch 1 "Export to PDF" --goal "Print a recipe as a one-page PDF with its ingredients and steps. The page size (A4 or US Letter) is the user's call." >/dev/null
bonsai edit estimate 2 M
command -v bonsai | grep -q "^$PWD/.venv/bin/bonsai$"
