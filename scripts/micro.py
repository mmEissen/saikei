"""Micro-test a wording change: single-shot samples with and without the guidance.

See ``evals/README.md`` for how to use it.
"""

import collections.abc
import dataclasses
import pathlib
import re
import statistics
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


LINE_LIMIT = 200
"""Characters of a matched line the report shows."""


@dataclasses.dataclass(frozen=True)
class Match:
    """One flag match in a reply: the line where the match starts."""

    flag: str
    line: str


def find_matches(
    text: str, flags: collections.abc.Mapping[str, re.Pattern[str]]
) -> list[Match]:
    """Return every match of every flag, flag by flag."""
    matches: list[Match] = []
    for flag, pattern in flags.items():
        for found in pattern.finditer(text):
            start = text.rfind("\n", 0, found.start()) + 1
            end = text.find("\n", found.start())
            line = text[start : end if end != -1 else len(text)].strip()
            matches.append(Match(flag, line[:LINE_LIMIT]))
    return matches


@dataclasses.dataclass(frozen=True)
class Sample:
    """One single-shot reply of one arm."""

    arm: str
    n: int
    text: str
    cost_usd: float
    errored: bool
    matches: list[Match]


def report(
    samples: collections.abc.Sequence[Sample],
    arm_names: collections.abc.Sequence[str],
    planned: int,
) -> str:
    """Return the table per arm, the control verdict, and every match."""
    width = max(len("arm"), *(len(arm) for arm in arm_names))
    rows = [f"{'arm':<{width}}  flagged  matches    cost    errored"]
    for arm in arm_names:
        of_arm = [sample for sample in samples if sample.arm == arm]
        good = [sample for sample in of_arm if not sample.errored]
        counts = [len(sample.matches) for sample in good]
        flagged = f"{sum(1 for count in counts if count)}/{len(good)}"
        mean = statistics.fmean(counts) if counts else 0.0
        stdev = statistics.pstdev(counts) if counts else 0.0
        cost = sum(sample.cost_usd for sample in of_arm)
        errored = len(of_arm) - len(good)
        rows.append(
            f"{arm:<{width}}  {flagged:<7}  {mean:.1f} ± {stdev:.1f}  ${cost:<6.2f}  {errored}"
        )
    control = [s for s in samples if s.arm == "without" and not s.errored]
    flagged_control = sum(1 for sample in control if sample.matches)
    rows.append("")
    if not control:
        rows.append("control: no samples")
    elif flagged_control:
        rows.append(f"control flagged {flagged_control}/{len(control)}")
    else:
        rows.append("control clean: nothing to fix")
    if len(samples) < planned:
        rows.append(f"ran {len(samples)} of {planned} samples (cost cap)")
    matched = [sample for sample in samples if sample.matches]
    if matched:
        rows.append("")
    for sample in sorted(matched, key=lambda s: (arm_names.index(s.arm), s.n)):
        for match in sample.matches:
            rows.append(f"{sample.arm}-{sample.n}  {match.flag}  {match.line}")
    return "\n".join(rows)
