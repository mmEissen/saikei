"""Micro-test a wording change: single-shot samples with and without the guidance.

See ``evals/README.md`` for how to use it.
"""

import collections.abc
import concurrent.futures
import dataclasses
import datetime
import json
import os
import pathlib
import re
import statistics
import subprocess
import tempfile

import click
import pydantic
import yaml

from saikei import prices


class CaseError(Exception):
    """A micro-test case that cannot run."""


@dataclasses.dataclass(frozen=True)
class Case:
    """A micro-test case, loaded from ``evals/micro/<name>.yaml``."""

    name: str
    description: str
    context: str
    """The context files, joined with an empty line."""
    guidance: str
    """The text under test; occurs exactly once in ``context``."""
    phrasings: dict[str, str]
    prompt: str
    flags: dict[str, re.Pattern[str]]


class CaseFile(pydantic.BaseModel):
    """The fields of a case YAML file."""

    model_config = pydantic.ConfigDict(extra="forbid")

    description: str
    context: list[str]
    guidance: str
    prompt: str
    phrasings: dict[str, str] = {}
    flags: dict[str, re.Pattern[str]] = {}

    @pydantic.field_validator("guidance")
    @classmethod
    def _strip_guidance(cls, value: str) -> str:
        return value.strip()

    @pydantic.field_validator("phrasings")
    @classmethod
    def _check_phrasings(cls, value: dict[str, str]) -> dict[str, str]:
        for fixed in ("with", "without"):
            if fixed in value:
                raise ValueError(f"a phrasing cannot be named {fixed}")
        return {name: text.strip() for name, text in value.items()}


def load_case(path: pathlib.Path, root: pathlib.Path) -> Case:
    """Load and check a case; context paths are relative to ``root``."""
    try:
        file = CaseFile.model_validate(yaml.safe_load(path.read_text()))
    except pydantic.ValidationError as error:
        problems = "; ".join(
            f"{'.'.join(str(part) for part in problem['loc'])}: {problem['msg']}"
            for problem in error.errors()
        )
        raise CaseError(f"{path.name}: {problems}") from None
    parts: list[str] = []
    for name in file.context:
        try:
            parts.append((root / name).read_text())
        except FileNotFoundError:
            raise CaseError(f"{path.name}: context file {name} not found") from None
    context = "\n\n".join(parts)
    count = context.count(file.guidance)
    if count == 0:
        raise CaseError(f"{path.name}: guidance not found in the context")
    if count > 1:
        raise CaseError(f"{path.name}: guidance occurs {count} times in the context")
    return Case(
        name=path.stem,
        description=file.description,
        context=context,
        guidance=file.guidance,
        phrasings=file.phrasings,
        prompt=file.prompt,
        flags=file.flags,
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


DEFAULT_COST_PER_SAMPLE = 0.03
"""Cost of one sample when no earlier run of the case shows it."""
MAX_OUTPUT_TOKENS = 1000
"""Ends a looping reply; micro replies need a few hundred tokens."""
OUTPUT_RESERVE_USD = (
    MAX_OUTPUT_TOKENS * max(price.output for price in prices.PRICES.values()) / 1e6
)
"""Most that the output of one sample can cost, on the dearest model."""


def sample(system: str, prompt: str, model: str | None) -> tuple[str, float, bool]:
    """Run one single-shot ``claude -p`` call; return its text, cost and whether it errored.

    An errored call's text is why it failed: stderr, else stdout.
    """
    cmd = [
        "claude", "-p", "--append-system-prompt", system, "--tools", "",
        "--safe-mode", "--no-session-persistence",
        "--output-format", "json",
    ]  # fmt: skip
    if model:
        cmd += ["--model", model]
    with tempfile.TemporaryDirectory() as cwd:
        done = subprocess.run(
            cmd,
            input=prompt,
            capture_output=True,
            text=True,
            cwd=cwd,
            check=False,
            env={**os.environ, "CLAUDE_CODE_MAX_OUTPUT_TOKENS": str(MAX_OUTPUT_TOKENS)},
        )
    try:
        data = json.loads(done.stdout)
    except json.JSONDecodeError:
        return done.stderr or done.stdout, 0.0, True
    cost = float(data.get("total_cost_usd", 0.0))
    if done.returncode or data.get("is_error"):
        return done.stderr or done.stdout, cost, True
    return str(data.get("result", "")), cost, False


def repo_root() -> pathlib.Path:
    """Return the root of the git repository around the current folder."""
    out = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
        check=True,
    )
    return pathlib.Path(out.stdout.strip())


def latest_cost(traces: pathlib.Path, case: str) -> float | None:
    """Return the mean sample cost of the case's newest run, if there is one."""
    name = re.compile(rf"micro-\d{{4}}-\d{{2}}-\d{{2}}-\d{{6}}-{re.escape(case)}")
    folders = sorted(
        folder
        for folder in traces.glob("micro-*")
        if name.fullmatch(folder.name) and (folder / "run.json").is_file()
    )
    if not folders:
        return None
    runs = json.loads((folders[-1] / "run.json").read_text())
    costs = [float(run["cost_usd"]) for run in runs if not run["errored"]]
    return statistics.fmean(costs) if costs else None


def estimate_usd(arm_count: int, runs: int, per_sample: float | None) -> float:
    """Return the expected cost of a run."""
    per = DEFAULT_COST_PER_SAMPLE if per_sample is None else per_sample
    return arm_count * runs * per


def _load(case: str, root: pathlib.Path) -> Case:
    path = pathlib.Path(case)
    if not path.is_file():
        path = root / "evals" / "micro" / f"{case}.yaml"
    if not path.is_file():
        raise click.BadParameter(f"no case file {path}", param_hint="CASE")
    try:
        return load_case(path, root)
    except CaseError as error:
        raise click.UsageError(str(error)) from None


@click.group()
def main() -> None:
    """Micro-test a wording change (see evals/README.md)."""


_case_argument = click.argument("case")
_runs_option = click.option(
    "--runs", default=5, show_default=True, help="Samples per arm."
)


@main.command()
@_case_argument
@_runs_option
def estimate(case: str, runs: int) -> None:
    """Print the expected cost of a run."""
    root = repo_root()
    loaded = _load(case, root)
    count = len(arms(loaded))
    per = latest_cost(root / "evals" / "traces", loaded.name)
    total = estimate_usd(count, runs, per)
    source = "default" if per is None else "latest run"
    per_text = DEFAULT_COST_PER_SAMPLE if per is None else per
    click.echo(
        f"{count} arms × {runs} runs × ${per_text:.3f} ({source}) = ${total:.2f}"
    )


@main.command()
@_case_argument
@_runs_option
@click.option(
    "--max-cost-usd",
    type=float,
    required=True,
    help="Start a sample only if it cannot push the total past this.",
)
@click.option("--model", default=None, help="Model for the samples.")
@click.option("--jobs", default=4, show_default=True, help="Samples in parallel.")
def run(
    case: str, runs: int, max_cost_usd: float, model: str | None, jobs: int
) -> None:
    """Sample every arm, print the report, keep the replies."""
    root = repo_root()
    loaded = _load(case, root)
    systems = arms(loaded)
    # Sample number first, so a run stopped by the cap leaves the arms balanced.
    planned = [(arm, n) for n in range(1, runs + 1) for arm in systems]
    samples: list[Sample] = []
    spent = 0.0

    def collect(
        done: collections.abc.Iterable[concurrent.futures.Future[Sample]],
    ) -> None:
        nonlocal spent
        for future in done:
            result = future.result()
            samples.append(result)
            spent += result.cost_usd

    def one(arm: str, n: int) -> Sample:
        text, cost, errored = sample(systems[arm], loaded.prompt, model)
        matches = [] if errored else find_matches(text, loaded.flags)
        return Sample(arm, n, text, cost, errored, matches)

    def reserve() -> float:
        return OUTPUT_RESERVE_USD + max((s.cost_usd for s in samples), default=0.0)

    def fits(running: int) -> bool:
        return spent + (running + 1) * reserve() <= max_cost_usd

    with concurrent.futures.ThreadPoolExecutor(jobs) as pool:
        pending: set[concurrent.futures.Future[Sample]] = set()
        for arm, n in planned:
            while pending and (len(pending) >= jobs or not fits(len(pending))):
                done, pending = concurrent.futures.wait(
                    pending, return_when=concurrent.futures.FIRST_COMPLETED
                )
                collect(done)
            if not fits(0):
                break
            pending.add(pool.submit(one, arm, n))
        collect(concurrent.futures.as_completed(pending))
    order = list(systems)
    samples.sort(key=lambda s: (order.index(s.arm), s.n))
    stamp = datetime.datetime.now().strftime("%Y-%m-%d-%H%M%S")
    folder = root / "evals" / "traces" / f"micro-{stamp}-{loaded.name}"
    folder.mkdir(parents=True)
    for result in samples:
        (folder / f"{result.arm}-{result.n}.md").write_text(result.text)
    (folder / "run.json").write_text(
        json.dumps(
            [
                {"arm": s.arm, "n": s.n, "cost_usd": s.cost_usd, "errored": s.errored}
                for s in samples
            ],
            indent=2,
        )
    )
    click.echo(f"{loaded.name}: {loaded.description}\n")
    click.echo(report(samples, order, len(planned)))
    click.echo(f"\nSpent ${spent:.2f}. Replies: {folder}")


if __name__ == "__main__":
    main()
