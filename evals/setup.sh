# Sourced by every case's scaffold.sh: installs bonsai into a venv in the workspace,
# where the eval sandbox can run it. bench.py prepends exports of the EVAL_* variables.
set -e
uv venv -q --python "${EVAL_PYTHON:-/opt/homebrew/bin/python3.14}" .venv
uv pip install -q --python .venv/bin/python "$EVAL_BONSAI_WHEEL"
export PATH="$PWD/.venv/bin:$PATH"
cp "$(dirname "$0")/../answer_proposals.py" .venv/answer_proposals.py
trap '.venv/bin/python .venv/answer_proposals.py --seed; nohup .venv/bin/python .venv/answer_proposals.py >/dev/null 2>&1 &' EXIT
