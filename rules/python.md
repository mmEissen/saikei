# Python Projects

## Tooling
- latest stable Python version
- uv for Python, venv and package management
- ruff for autoformatting
- pytest for testing
- pyright for static type checks, with `typeCheckingMode = "strict"`
- configure tools in `pyproject.toml`

## Styleguide

### General
- import modules, not classes or functions
- use private naming (leading underscore) sparingly
- strictly type everything
- avoid `Any`
- every `# type: ignore` needs a comment explaining why
- use numpy style docstrings where the function signature is not enough, e.g. to document side effects, implementation limitations, or important public interfaces

### Tests
- test all public functions
- use the arrange act assert pattern in tests: separate the sections with a blank line, no `# Arrange`/`# Act`/`# Assert` comments
- use classes to structure tests:
  - `class TestSomeFunction` contains tests for `def some_function`
  - `TestSomeFunction.test_happy_path` is the bare minimum
  - Other methods test special cases. Example: `TestSomeFunction.test_raises_for_empty_strings`
  - Use `@pytest.mark.parametrize` with `pytest.param(..., id="meaningful_name")` to test multiple cases following similar patterns

## Suggested dependencies

- pydantic for json encoding, json decoding, settings, etc.
- flask for web apps
- sqlalchemy for ORM