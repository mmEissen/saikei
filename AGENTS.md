# Agent Instructions

Follow the rules in [rules/general.md](rules/general.md) and the language rules in [rules/python.md](rules/python.md).

## Rule Precedence
In order, higher takes precedence over lower.
- This file
- `python.md`
- `general.md`

## Commands
- Install: `poetry install`
- Test: `poetry run pytest`
- Lint/format: `poetry run ruff format && poetry run ruff check`
- Type check: `poetry run pyright`
- Build: `poetry build`
- New migration (after changing `src/saikei/models.py`; set the next `rev_id` and a short message, then review and clean up the generated file in `src/saikei/migrations/versions/`):
  ```sh
  poetry run python -c 'import pathlib, tempfile, alembic.command, sqlalchemy; from saikei import db
  with tempfile.TemporaryDirectory() as d:
      engine = db.open_database(pathlib.Path(d) / "x.db")
      alembic.command.revision(db.alembic_config(engine), "MESSAGE", autogenerate=True, rev_id="0002")'
  ```

## Planning
The plan lives in bonsai, not in files: `bonsai list` / `bonsai ui`. Start work with `/bonsai:next-task`.

## Project-specific rules
- Released to PyPI as `saikei`. Every push to `main` publishes the version in `pyproject.toml` if that version is not on PyPI yet, so bump the version to release.
