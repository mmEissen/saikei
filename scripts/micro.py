"""Micro-test a wording change: single-shot samples with and without the guidance.

See ``evals/README.md`` for how to use it.
"""

import dataclasses
import pathlib
import re
import tomllib


class CaseError(Exception):
    """A micro-test case that cannot run."""


@dataclasses.dataclass(frozen=True)
class Case:
    """A micro-test case, loaded from ``evals/micro/<name>.toml``."""

    name: str
    description: str
    context: str
    """The context files, joined with an empty line."""
    guidance: str
    """The text under test; occurs exactly once in ``context``."""
    phrasings: dict[str, str]
    prompt: str
    flags: dict[str, re.Pattern[str]]


def load_case(path: pathlib.Path, root: pathlib.Path) -> Case:
    """Load and check a case; context paths are relative to ``root``."""
    with path.open("rb") as file:
        data = tomllib.load(file)
    parts: list[str] = []
    for name in data["context"]:
        try:
            parts.append((root / name).read_text())
        except FileNotFoundError:
            raise CaseError(f"{path.name}: context file {name} not found") from None
    context = "\n\n".join(parts)
    guidance = str(data["guidance"]).strip()
    count = context.count(guidance)
    if count == 0:
        raise CaseError(f"{path.name}: guidance not found in the context")
    if count > 1:
        raise CaseError(f"{path.name}: guidance occurs {count} times in the context")
    flags: dict[str, re.Pattern[str]] = {}
    for flag, pattern in data.get("flags", {}).items():
        try:
            flags[flag] = re.compile(pattern)
        except re.error as error:
            raise CaseError(f"{path.name}: flag {flag}: {error}") from None
    return Case(
        name=path.stem,
        description=str(data["description"]),
        context=context,
        guidance=guidance,
        phrasings={
            name: str(text).strip() for name, text in data.get("phrasings", {}).items()
        },
        prompt=str(data["prompt"]),
        flags=flags,
    )


def arms(case: Case) -> dict[str, str]:
    """Return the system text per arm: ``with``, ``without``, then each phrasing."""
    result = {"with": case.context, "without": case.context.replace(case.guidance, "")}
    for name, text in case.phrasings.items():
        result[name] = case.context.replace(case.guidance, text)
    return result
