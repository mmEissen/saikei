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

## Project-specific rules
- Released to PyPI as `aiprojman`. Every push to `main` publishes the version in `pyproject.toml` if that version is not on PyPI yet, so bump the version to release.
