"""Run bonsai's scenario benchmarks and compare them against a baseline.

See ``evals/README.md`` for how to use it.
"""

import collections.abc
import dataclasses
import json
import pathlib
import statistics
import typing


@dataclasses.dataclass(frozen=True)
class Stat:
    """Mean and population standard deviation of some values."""

    mean: float
    stdev: float

    @classmethod
    def of(cls, values: collections.abc.Sequence[float]) -> Stat:
        if not values:
            return cls(0, 0)
        return cls(statistics.fmean(values), statistics.pstdev(values))

    def to_json(self) -> dict[str, float]:
        return {"mean": self.mean, "stdev": self.stdev}

    @classmethod
    def from_json(cls, data: collections.abc.Mapping[str, object]) -> Stat:
        return cls(_float(data["mean"]), _float(data["stdev"]))


@dataclasses.dataclass(frozen=True)
class RunUsage:
    """What one agent run used, from its trace's final ``result`` line."""

    cost_usd: float
    input_tokens: int
    """Uncached input plus cache writes plus cache reads."""
    output_tokens: int
    turns: int
    model: str


@dataclasses.dataclass(frozen=True)
class CaseStats:
    """One case's results over its runs."""

    runs: int
    errored: int
    """Runs that failed to run at all; they count as failed and have no usage."""
    pass_rate: float
    grader_pass_rates: dict[str, float]
    """Per grader, over the runs that were graded."""
    cost_usd: Stat
    input_tokens: Stat
    output_tokens: Stat
    turns: Stat

    def to_json(self) -> dict[str, object]:
        return {
            "runs": self.runs,
            "errored": self.errored,
            "pass_rate": self.pass_rate,
            "grader_pass_rates": self.grader_pass_rates,
            "cost_usd": self.cost_usd.to_json(),
            "input_tokens": self.input_tokens.to_json(),
            "output_tokens": self.output_tokens.to_json(),
            "turns": self.turns.to_json(),
        }

    @classmethod
    def from_json(cls, data: collections.abc.Mapping[str, object]) -> CaseStats:
        rates = _mapping(data["grader_pass_rates"])
        return cls(
            runs=_int(data["runs"]),
            errored=_int(data["errored"]),
            pass_rate=_float(data["pass_rate"]),
            grader_pass_rates={name: _float(rate) for name, rate in rates.items()},
            cost_usd=Stat.from_json(_mapping(data["cost_usd"])),
            input_tokens=Stat.from_json(_mapping(data["input_tokens"])),
            output_tokens=Stat.from_json(_mapping(data["output_tokens"])),
            turns=Stat.from_json(_mapping(data["turns"])),
        )


def trace_usage(path: pathlib.Path) -> RunUsage | None:
    """Return the usage in a run's ``trace.jsonl``, or ``None`` if it has no result."""
    result: collections.abc.Mapping[str, object] | None = None
    for line in path.read_text().splitlines():
        event = _mapping(json.loads(line))
        if event.get("type") == "result":
            result = event
    if result is None:
        return None
    usage = _mapping(result["usage"])
    models = list(_mapping(result.get("modelUsage", {})))
    return RunUsage(
        cost_usd=_float(result["total_cost_usd"]),
        input_tokens=_int(usage.get("input_tokens", 0))
        + _int(usage.get("cache_creation_input_tokens", 0))
        + _int(usage.get("cache_read_input_tokens", 0)),
        output_tokens=_int(usage.get("output_tokens", 0)),
        turns=_int(result.get("num_turns", 0)),
        model=models[0] if models else "",
    )


def summarise(
    eval_result: collections.abc.Mapping[str, object],
) -> dict[str, CaseStats]:
    """Return per-case stats from the JSON of ``claude plugin eval --json``."""
    stats: dict[str, CaseStats] = {}
    for case in _sequence(eval_result["cases"]):
        case = _mapping(case)
        runs = [_mapping(run) for run in _sequence(_mapping(case["arms"])["with"])]
        usages: list[RunUsage] = []
        grader_results: dict[str, list[bool]] = collections.defaultdict(list)
        errored = 0
        for run in runs:
            trace = run.get("tracePath")
            usage = (
                trace_usage(pathlib.Path(trace))
                if isinstance(trace, str) and trace
                else None
            )
            if run.get("error") or usage is None:
                errored += 1
            else:
                usages.append(usage)
            for grader in _sequence(run.get("graders", [])):
                grader = _mapping(grader)
                grader_results[str(grader["name"])].append(grader["passed"] is True)
        stats[str(case["name"])] = CaseStats(
            runs=len(runs),
            errored=errored,
            pass_rate=sum(run.get("passed") is True for run in runs) / len(runs)
            if runs
            else 0,
            grader_pass_rates={
                name: sum(passed) / len(passed)
                for name, passed in grader_results.items()
            },
            cost_usd=Stat.of([u.cost_usd for u in usages]),
            input_tokens=Stat.of([u.input_tokens for u in usages]),
            output_tokens=Stat.of([u.output_tokens for u in usages]),
            turns=Stat.of([u.turns for u in usages]),
        )
    return stats


def _mapping(value: object) -> collections.abc.Mapping[str, object]:
    if not isinstance(value, dict):
        raise TypeError(f"expected a JSON object, got {value!r}")
    return typing.cast(dict[str, object], value)


def _sequence(value: object) -> collections.abc.Sequence[object]:
    if not isinstance(value, list):
        raise TypeError(f"expected a JSON array, got {value!r}")
    return typing.cast(list[object], value)


def _float(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise TypeError(f"expected a number, got {value!r}")
    return float(value)


def _int(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"expected an integer, got {value!r}")
    return value
