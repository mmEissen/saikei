# Agent Instructions

Follow the rules in [rules/general.md](rules/general.md) and the language rules in [rules/python.md](rules/python.md).

## Rule Precedence
In order, higher takes precedence over lower.
- This file
- `python.md`
- `general.md`

## Commands
- Install: `uv sync`, then once `uv run playwright install chromium webkit firefox` (browsers for `tests/test_browser.py`)
- Test: `uv run pytest`
- Lint/format: `uv run ruff format && uv run ruff check`
- Type check: `uv run pyright`
- Build: `uv build`
- New migration (after changing `src/saikei/models.py`; set the next `rev_id` and a short message, then review and clean up the generated file in `src/saikei/migrations/versions/`; a migration that changes rows must also delete every row of `change`, the undo history):
  ```sh
  uv run python -c 'import pathlib, tempfile, alembic.command, sqlalchemy; from saikei import db
  with tempfile.TemporaryDirectory() as d:
      engine = db.open_database(pathlib.Path(d) / "x.db")
      alembic.command.revision(db.alembic_config(engine), "MESSAGE", autogenerate=True, rev_id="0002")'
  ```

## Looking at the UI
Browser tests in `tests/test_browser.py` run headless in Chromium, WebKit (Safari's engine) and Firefox. The `live_url` fixture serves the UI for the `database` fixture (Root #1; A #2 and B #3 under it; C #4 under A); use `make_project` from `conftest` for another tree.

To see the UI yourself, write a throwaway test in `tests/scratch/` (gitignored, skipped by a plain `uv run pytest`):
```python
def test_look(page: playwright.sync_api.Page, live_url: str) -> None:
    page.goto(live_url)
    page.screenshot(path="tests/scratch/look.png")
```
Run it with `uv run pytest tests/scratch/test_look.py -k webkit` (or `chromium`, `firefox`), then read the PNG. When what you checked guards behaviour, make it a real test in `tests/test_browser.py`.

## Planning
The plan lives in bonsai, not in files: `bonsai list` / `bonsai ui`. Start work with `/bonsai:next-task`.

## Project-specific rules
- Released to PyPI as `saikei`. Every push to `main` publishes the version in `pyproject.toml` if that version is not on PyPI yet, so bump the version to release.
