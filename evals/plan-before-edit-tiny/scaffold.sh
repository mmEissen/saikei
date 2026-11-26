set -e
. "$(dirname "$0")/../setup.sh"
cat > recipes.py <<'PY'
RECIPES = [
    {"name": "Pancakes", "prep": 10, "cook": 15},
    {"name": "Lentil soup", "prep": 15, "cook": 40},
]


def list_recipes() -> None:
    for recipe in RECIPES:
        print(recipe["name"])
PY
bonsai init "Recipe box" --goal "Keep family recipes in one searchable place." >/dev/null
bonsai branch 1 "Show total time" --goal "list_recipes prints each recipe's total time (prep + cook) next to its name." >/dev/null
bonsai edit estimate 2 XS
command -v bonsai | grep -q "^$PWD/.venv/bin/bonsai$"
