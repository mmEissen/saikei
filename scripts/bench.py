"""Run bonsai's scenario benchmarks and compare them against a baseline.

See ``evals/README.md`` for how to use it.
"""

import collections.abc
import contextlib
import dataclasses
import datetime
import json
import os
import pathlib
import re
import shlex
import shutil
import statistics
import subprocess
import tempfile
import typing

import click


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
    eval_result: collections.abc.Mapping[str, object], arm: str = "with"
) -> dict[str, CaseStats]:
    """Return per-case stats of one arm from the JSON of ``claude plugin eval --json``.

    ``arm`` is ``with`` (the plugin loaded) or ``without`` (the no-plugin control);
    cases without that arm are left out.
    """
    stats: dict[str, CaseStats] = {}
    for case in _sequence(eval_result["cases"]):
        case = _mapping(case)
        arms = _mapping(case["arms"])
        if arm not in arms:
            continue
        runs = [_mapping(run) for run in _sequence(arms[arm])]
        usages: list[RunUsage] = []
        grader_results: dict[str, list[bool]] = collections.defaultdict(list)
        errored = 0
        passed = 0
        for run in runs:
            usage = _completed_usage(run)
            if usage is None:
                errored += 1
            else:
                usages.append(usage)
                passed += _passed(run)
            for grader in _sequence(run.get("graders", [])):
                grader = _mapping(grader)
                grader_results[str(grader["name"])].append(grader["passed"] is True)
        stats[str(case["name"])] = CaseStats(
            runs=len(runs),
            errored=errored,
            pass_rate=passed / len(runs) if runs else 0,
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


IGNORED_PREFIXES = ("src/saikei/static/", "src/saikei/templates/", "src/saikei/web.py")
"""Changes under these paths touch only the web UI, so they keep a baseline valid."""

DEFAULT_COST_PER_RUN = 0.30
"""Estimated cost of one run of a case that has no stored result yet."""

_TAGS = re.compile(r"^tags:(.*)$", re.MULTILINE)
_FLOW_LIST = re.compile(r"^\s*\[(.*)\]\s*$")


@dataclasses.dataclass(frozen=True)
class TagResult:
    """The stored results of one tag's cases, as committed in ``evals/results/``."""

    tag: str
    commit: str
    dirty: bool
    """Whether the working tree had uncommitted changes when it ran."""
    claude_version: str
    model: str
    runs: int
    date: str
    cases: dict[str, CaseStats]
    control: dict[str, CaseStats] = dataclasses.field(
        default_factory=dict[str, CaseStats]
    )
    """The same cases without the plugin, when run with ``--control``."""

    @classmethod
    def load(cls, path: pathlib.Path) -> TagResult | None:
        """Return the result stored at ``path``, or ``None`` if there is none."""
        if not path.exists():
            return None
        data = _mapping(json.loads(path.read_text()))
        return cls(
            tag=str(data["tag"]),
            commit=str(data["commit"]),
            dirty=data["dirty"] is True,
            claude_version=str(data["claude_version"]),
            model=str(data["model"]),
            runs=_int(data["runs"]),
            date=str(data["date"]),
            cases={
                name: CaseStats.from_json(_mapping(stats))
                for name, stats in _mapping(data["cases"]).items()
            },
            control={
                name: CaseStats.from_json(_mapping(stats))
                for name, stats in _mapping(data.get("control", {})).items()
            },
        )

    def save(self, path: pathlib.Path) -> None:
        data = dataclasses.asdict(self) | {
            "cases": {name: stats.to_json() for name, stats in self.cases.items()},
            "control": {name: stats.to_json() for name, stats in self.control.items()},
        }
        path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")


def case_tags(case_yaml: str) -> list[str]:
    """Return the tags of a ``case.yaml``, which must be a one-line ``tags: [a, b]``."""
    line = _TAGS.search(case_yaml)
    if line is None:
        return []
    items = _FLOW_LIST.match(line.group(1))
    if items is None:
        raise ValueError(
            f"write tags on one line as tags: [a, b], got {line.group(0)!r}"
        )
    return [tag.strip() for tag in items.group(1).split(",") if tag.strip()]


def cases_for_tags(
    evals_dir: pathlib.Path, tags: collections.abc.Collection[str]
) -> list[str]:
    """Return the names of the cases in ``evals_dir`` that have any of ``tags``."""
    return sorted(
        path.parent.name
        for path in evals_dir.glob("*/case.yaml")
        if set(case_tags(path.read_text())) & set(tags)
    )


def baseline_valid(
    result: TagResult,
    claude_version: str,
    model: str,
    changed_paths: collections.abc.Collection[str],
) -> bool:
    """Return whether a stored result can stand in for a fresh baseline run.

    ``changed_paths`` are the paths changed since ``result.commit`` in ``src/saikei``
    and in the result's case directories.
    """
    return (
        not result.dirty
        and result.claude_version == claude_version
        and result.model == model
        and all(path.startswith(IGNORED_PREFIXES) for path in changed_paths)
    )


def estimate_usd(
    cases: collections.abc.Collection[str],
    stored: collections.abc.Mapping[str, CaseStats],
    runs: int,
    arms: int,
) -> float:
    """Return the expected cost of running ``cases``, from stored costs per run."""
    per_run = sum(
        stored[case].cost_usd.mean if case in stored else DEFAULT_COST_PER_RUN
        for case in cases
    )
    return per_run * runs * arms


EVAL_FLAGS = (
    "--scaffold", "--trust-plugin", "--no-publish",
    "--allow-tools", "Bash", "Edit", "Write", "--keep-temp",
)  # fmt: skip
_ROUTINE_EVAL_LINES = ("⚠ kept", "Note: --scaffold", "Report:", "Wrote ")
"""Lines the eval prints on every run; anything else on stderr is shown."""
DEFAULT_PYTHON = "/opt/homebrew/bin/python3.14"
"""Python for the workspace venv: it must be readable inside the eval sandbox."""


def assemble_suite(
    plugin_dir: pathlib.Path,
    evals_dir: pathlib.Path,
    dest: pathlib.Path,
    setup_env: collections.abc.Mapping[str, str],
) -> pathlib.Path:
    """Copy a plugin and the eval cases (without results or traces) into a temp suite.

    Scaffolds don't see the environment ``claude plugin eval`` runs in, so
    ``setup_env`` is written as exports at the top of the copied ``setup.sh``.
    """
    suite = dest / "bonsai"
    shutil.copytree(plugin_dir, suite)
    shutil.copytree(
        evals_dir, suite / "evals", ignore=shutil.ignore_patterns("results", "traces")
    )
    setup = suite / "evals" / "setup.sh"
    exports = "".join(
        f"export {name}={shlex.quote(value)}\n" for name, value in setup_env.items()
    )
    setup.write_text(exports + setup.read_text())
    return suite


def comparison_table(
    baseline: collections.abc.Mapping[str, CaseStats] | None,
    current: collections.abc.Mapping[str, CaseStats],
    control: collections.abc.Mapping[str, CaseStats] | None = None,
) -> str:
    """Return a per-case table of the current arm against the baseline, if any.

    With ``control`` (the no-plugin arm) a ``control`` column comes first.
    """
    lines: list[str] = []

    def cell(text: str) -> str:
        return f"{text:>20}"

    for name, now in current.items():
        then = baseline.get(name) if baseline is not None else None
        ctl = control.get(name) if control is not None else None
        lines.append(f"{name}  ({now.runs} runs, {now.errored} errored)")
        rates = [
            ("pass rate", now.pass_rate,
             then.pass_rate if then else None, ctl.pass_rate if ctl else None),
        ]  # fmt: skip
        rates += [
            (f"grader {g}", rate,
             then.grader_pass_rates.get(g) if then else None,
             ctl.grader_pass_rates.get(g) if ctl else None)
            for g, rate in now.grader_pass_rates.items()
        ]  # fmt: skip
        for label, rate, old, ctl_rate in rates:
            row = f"  {label:<28}"
            if control is not None:
                row += cell(f"{ctl_rate:.2f}" if ctl_rate is not None else "")
            row += cell(f"{old:.2f}" if old is not None else "")
            row += cell(f"{rate:.2f}")
            if old is not None:
                row += f"{rate - old:>+12.2f}"
            lines.append(row)
        stats = [
            ("cost $", now.cost_usd, then.cost_usd if then else None,
             ctl.cost_usd if ctl else None, ".3f"),
            ("input tokens", now.input_tokens, then.input_tokens if then else None,
             ctl.input_tokens if ctl else None, ".0f"),
            ("output tokens", now.output_tokens, then.output_tokens if then else None,
             ctl.output_tokens if ctl else None, ".0f"),
            ("turns", now.turns, then.turns if then else None,
             ctl.turns if ctl else None, ".1f"),
        ]  # fmt: skip
        for label, stat, old, ctl_stat, fmt in stats:
            row = f"  {label:<28}"
            if control is not None:
                row += cell(
                    f"{ctl_stat.mean:{fmt}} ± {ctl_stat.stdev:{fmt}}"
                    if ctl_stat
                    else ""
                )
            row += cell(f"{old.mean:{fmt}} ± {old.stdev:{fmt}}" if old else "")
            row += cell(f"{stat.mean:{fmt}} ± {stat.stdev:{fmt}}")
            if old is not None:
                row += f"{stat.mean - old.mean:>+12{fmt}}"
                if abs(stat.mean - old.mean) <= stat.stdev + old.stdev:
                    row += "  within noise"
            lines.append(row)
    header = f"  {'':<28}"
    if control is not None:
        header += cell("control")
    header += f"{cell('baseline')}{cell('current')}{'delta':>12}"
    return "\n".join([header, *lines])


@dataclasses.dataclass(frozen=True)
class _Arm:
    stats: dict[str, CaseStats]
    cost_usd: float
    claude_version: str
    model: str
    partial: bool
    problems: list[str]
    """What the eval reported on stderr, without its routine notes."""
    verdicts: list[str]
    control: dict[str, CaseStats]
    """The no-plugin arm; empty unless run with ``control``."""


def _run(
    argv: list[str], cwd: pathlib.Path, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        argv, cwd=cwd, env=env, check=True, capture_output=True, text=True
    )


def _git(root: pathlib.Path, *args: str) -> str:
    return _run(["git", *args], root).stdout.strip()


@contextlib.contextmanager
def _checkout(
    root: pathlib.Path, ref: str | None, tmp: pathlib.Path
) -> collections.abc.Generator[pathlib.Path]:
    """Yield the working tree for ``None``, else a temporary worktree at ``ref``."""
    if ref is None:
        yield root
        return
    path = tmp / "checkout"
    _git(root, "worktree", "add", "--detach", str(path), ref)
    try:
        yield path
    finally:
        _git(root, "worktree", "remove", "--force", str(path))


def _run_arm(
    root: pathlib.Path,
    ref: str | None,
    tags: collections.abc.Sequence[str],
    case: str | None,
    runs: int,
    max_cost_usd: float,
    traces: pathlib.Path,
    control: bool = False,
) -> _Arm:
    """Run the working tree's cases against the plugin and CLI at ``ref``.

    With ``control`` the eval also runs each case without the plugin. Each run's trace and the eval's JSON are copied to ``traces`` before the eval's run
    directories are removed.
    """
    with (
        tempfile.TemporaryDirectory(prefix="bench-") as tmp_name,
        _checkout(root, ref, pathlib.Path(tmp_name)) as checkout,
    ):
        tmp = pathlib.Path(tmp_name)
        wheels = tmp / "wheel"
        _run(["uv", "build", "--wheel", "--out-dir", str(wheels)], checkout)
        wheel = next(wheels.glob("*.whl"))
        suite = assemble_suite(
            checkout / "src" / "saikei" / "claude_plugin",
            root / "evals",
            tmp / "suite",
            {
                "EVAL_BONSAI_WHEEL": str(wheel),
                "EVAL_PYTHON": os.environ.get("EVAL_PYTHON", DEFAULT_PYTHON),
            },
        )
        env = os.environ | {"PATH": f".venv/bin:{os.environ.get('PATH', '')}"}
        json_path = tmp / "result.json"
        argv = ["claude", "plugin", "eval", str(suite), *EVAL_FLAGS]
        argv += ["--ablation", "with-without" if control else "none"]
        argv += [arg for tag in tags for arg in ("--tag", tag)]
        argv += ["--case", case] if case else []
        argv += ["--runs", str(runs), "--max-cost-usd", f"{max_cost_usd:.2f}"]
        argv += ["--json", str(json_path)]
        if shutil.which("caffeinate"):
            # macOS: an idle sleep mid-run kills scaffolds and stalls runs.
            argv = ["caffeinate", "-i", *argv]
        click.echo(f"running {'working tree' if ref is None else ref} …", err=True)
        # Exit 1 means a case scored below threshold, 2 the cost cap: both still
        # write the JSON, so its absence is the failure.
        process = subprocess.run(
            argv, check=False, cwd=suite, env=env, capture_output=True, text=True
        )
        if not json_path.exists():
            raise click.ClickException(f"eval wrote no result:\n{process.stderr}")
        data = _mapping(json.loads(json_path.read_text()))
        try:
            try:
                keep_traces(data, traces)
            except OSError as error:
                # Traces are diagnostics: losing them must not lose a paid run.
                click.echo(f"traces not kept: {error}", err=True)
            return _Arm(
                stats=summarise(data),
                cost_usd=_float(data.get("costUsd", 0)),
                claude_version=str(data.get("claudeVersion", "")),
                model=_model(data),
                partial=data.get("partial") is True,
                problems=[
                    line
                    for line in process.stderr.splitlines()
                    if line.strip() and not line.startswith(_ROUTINE_EVAL_LINES)
                ],
                verdicts=failed_verdicts(data),
                control=summarise(data, "without"),
            )
        finally:
            remove_kept_dirs(data)


def failed_verdicts(eval_result: collections.abc.Mapping[str, object]) -> list[str]:
    """Return one line per failed grader per run: its explanation and evidence."""
    lines: list[str] = []
    for case in _sequence(eval_result["cases"]):
        case = _mapping(case)
        runs = _sequence(_mapping(case["arms"])["with"])
        for number, run in enumerate(runs, start=1):
            run = _mapping(run)
            if _completed_usage(run) is None:
                reason = (
                    run.get("error") or "no result in its trace (killed or timed out?)"
                )
                lines.append(f"{case['name']} run {number} errored: {reason}")
                continue
            for grader in _sequence(run.get("graders", [])):
                grader = _mapping(grader)
                if grader["passed"] is True:
                    continue
                line = f"{case['name']} run {number} {grader['name']}: "
                line += str(grader.get("explanation", ""))
                evidence = " ".join(str(grader.get("evidence") or "").split())
                if evidence:
                    line += f" | {evidence[:300]}"
                lines.append(line)
    return lines


def remove_kept_dirs(eval_result: collections.abc.Mapping[str, object]) -> None:
    """Delete the run directories ``--keep-temp`` kept (``<dir>/out/trace.jsonl``).

    The eval leaves them read-only, so permissions are restored first.
    """
    for _, _, _, run in _all_runs(eval_result):
        trace = run.get("tracePath")
        if not isinstance(trace, str) or not trace:
            continue
        kept = pathlib.Path(trace).parent.parent
        if pathlib.Path(trace).parent.name != "out" or not kept.name.startswith("e-"):
            click.echo(f"not removing {kept}: not a kept eval run directory", err=True)
            continue
        if not kept.exists():
            continue
        for directory in [kept, *(p for p in kept.rglob("*") if p.is_dir())]:
            directory.chmod(0o700)
        shutil.rmtree(kept)


def keep_traces(
    eval_result: collections.abc.Mapping[str, object], dest: pathlib.Path
) -> None:
    """Copy each run's trace to ``dest/<case>-<n>.jsonl`` and the eval JSON to ``dest``.

    Control runs (the ``without`` arm) go to ``dest/control-<case>-<n>.jsonl``. Runs
    without a trace file (errored, or already removed) are skipped.
    """
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "result.json").write_text(json.dumps(eval_result, indent=2) + "\n")
    for name, arm, number, run in _all_runs(eval_result):
        trace = run.get("tracePath")
        if isinstance(trace, str) and trace and pathlib.Path(trace).is_file():
            prefix = "control-" if arm == "without" else ""
            shutil.copyfile(trace, dest / f"{prefix}{name}-{number}.jsonl")


def _all_runs(
    eval_result: collections.abc.Mapping[str, object],
) -> collections.abc.Iterator[
    tuple[str, str, int, collections.abc.Mapping[str, object]]
]:
    """Yield case name, arm, run number (from 1) and run for every run of every arm."""
    for case in _sequence(eval_result["cases"]):
        case = _mapping(case)
        for arm, runs in _mapping(case["arms"]).items():
            for number, run in enumerate(_sequence(runs), start=1):
                yield str(case["name"]), arm, number, _mapping(run)


def _model(eval_result: collections.abc.Mapping[str, object]) -> str:
    for _, _, _, run in _all_runs(eval_result):
        trace = run.get("tracePath")
        if isinstance(trace, str) and trace and pathlib.Path(trace).exists():
            usage = trace_usage(pathlib.Path(trace))
            if usage is not None and usage.model:
                return usage.model
    return ""


def _arm_name(ref: str | None) -> str:
    """Return the traces folder name for an arm: the ref, or ``working-tree``."""
    return "working-tree" if ref is None else ref.replace("/", "-")


def _results_path(root: pathlib.Path, tag: str) -> pathlib.Path:
    return root / "evals" / "results" / f"{tag}.json"


def _run_baselines(
    root: pathlib.Path,
    baseline: str,
    tags: collections.abc.Sequence[str],
    case: str | None,
    runs: int,
    max_cost_usd: float,
    current: _Arm,
    spent: float,
    traces: pathlib.Path,
) -> tuple[dict[str, CaseStats], float]:
    """Return the baseline stats for ``baseline`` (a ref or "auto") and the new spend.

    Each ref's traces go to ``traces/<ref>``.
    """
    previous: dict[str, CaseStats] = {}
    if baseline != "auto":
        arm = _run_arm(
            root, baseline, tags, case, runs, max_cost_usd - spent,
            traces / _arm_name(baseline),
        )  # fmt: skip
        return arm.stats, spent + arm.cost_usd
    rerun: dict[str, list[str]] = collections.defaultdict(list)
    for tag in tags:
        stored = TagResult.load(_results_path(root, tag))
        if stored is None:
            continue
        changed = _git(
            root, "diff", "--name-only", stored.commit, "--", "src/saikei",
            *(f"evals/{name}" for name in stored.cases),
        ).splitlines()  # fmt: skip
        if baseline_valid(stored, current.claude_version, current.model, changed):
            previous |= stored.cases
        else:
            rerun[stored.commit].append(tag)
    for commit, commit_tags in rerun.items():
        if spent >= max_cost_usd:
            click.echo(f"baseline at {commit} skipped: the cost cap was reached")
            continue
        arm = _run_arm(
            root, commit, commit_tags, case, runs, max_cost_usd - spent,
            traces / _arm_name(commit),
        )  # fmt: skip
        spent += arm.cost_usd
        previous |= arm.stats
    return previous, spent


@click.group()
def main() -> None:
    """Run bonsai's scenario benchmarks (see evals/README.md)."""


_tags_option = click.option(
    "--tag", "tags", multiple=True, required=True, help="Run the cases with this tag."
)
_runs_option = click.option(
    "--runs", default=5, show_default=True, help="Runs per case."
)
_control_option = click.option(
    "--control",
    is_flag=True,
    help="Also run the working tree's cases without the plugin (doubles the cost).",
)
_baseline_option = click.option(
    "--baseline",
    default=None,
    help="Git ref to compare against, or 'auto' to use stored results while valid.",
)


@main.command()
@_tags_option
@click.option(
    "--case",
    default=None,
    help="Only cases matching this glob; results are not stored.",
)
@_runs_option
@click.option(
    "--max-cost-usd", type=float, required=True, help="Hard cap for all arms together."
)
@_baseline_option
@_control_option
def run(
    tags: tuple[str, ...],
    case: str | None,
    runs: int,
    max_cost_usd: float,
    baseline: str | None,
    control: bool,
) -> None:
    """Run the tagged cases on the working tree, compare with a baseline, store results."""
    root = pathlib.Path(_git(pathlib.Path.cwd(), "rev-parse", "--show-toplevel"))
    # What is being measured: read before the run, which can take many minutes.
    commit = _git(root, "rev-parse", "HEAD")
    dirty = bool(_git(root, "status", "--porcelain", "--", ".", ":!evals/results"))
    stamp = datetime.datetime.now().strftime("%Y-%m-%d-%H%M%S")
    traces = root / "evals" / "traces" / f"{stamp}-{commit[:7]}"
    current = _run_arm(
        root, None, tags, case, runs, max_cost_usd, traces / _arm_name(None), control
    )
    spent = current.cost_usd
    previous: dict[str, CaseStats] = {}
    if baseline is not None and (current.partial or spent >= max_cost_usd):
        click.echo("baseline skipped: the cost cap was reached by the working tree")
    elif baseline is not None:
        try:
            previous, spent = _run_baselines(
                root, baseline, tags, case, runs, max_cost_usd, current, spent, traces
            )
        except (click.ClickException, subprocess.CalledProcessError) as error:
            message = (
                error.message if isinstance(error, click.ClickException) else error
            )
            click.echo(f"baseline failed: {message}")
    for line in current.problems:
        click.echo(f"eval: {line}")
    click.echo(
        comparison_table(
            previous if baseline else None,
            current.stats,
            current.control if control else None,
        )
    )
    if current.verdicts:
        click.echo("failed graders:")
        for line in current.verdicts:
            click.echo(f"  {line}")
    click.echo(f"traces: {traces.relative_to(root)}")
    click.echo(f"spent ${spent:.2f} of ${max_cost_usd:.2f}")
    if current.partial:
        click.echo("cost cap hit: results are partial and not stored")
        return
    if case is not None:
        click.echo("--case given: results are not stored")
        return
    for tag in tags:
        names = cases_for_tags(root / "evals", [tag])
        path = _results_path(root, tag)
        path.parent.mkdir(parents=True, exist_ok=True)
        TagResult(
            tag=tag,
            commit=commit,
            dirty=dirty,
            claude_version=current.claude_version,
            model=current.model,
            runs=runs,
            date=datetime.date.today().isoformat(),
            cases={n: s for n, s in current.stats.items() if n in names},
            control={n: s for n, s in current.control.items() if n in names},
        ).save(path)
        click.echo(f"stored {path.relative_to(root)}")


@main.command()
@_tags_option
@_runs_option
@_baseline_option
@_control_option
def estimate(
    tags: tuple[str, ...], runs: int, baseline: str | None, control: bool
) -> None:
    """Print the expected cost of a run, to ask for a budget.

    With a baseline it assumes the baseline has to be rerun (the worst case).
    """
    root = pathlib.Path(_git(pathlib.Path.cwd(), "rev-parse", "--show-toplevel"))
    cases = cases_for_tags(root / "evals", tags)
    stored: dict[str, CaseStats] = {}
    for tag in tags:
        result = TagResult.load(_results_path(root, tag))
        if result is not None:
            stored |= result.cases
    arms = 1 + bool(baseline) + control
    cost = estimate_usd(cases, stored, runs, arms)
    click.echo(
        f"estimated ${cost:.2f} for {len(cases)} cases × {runs} runs × {arms} arms"
    )


def _usage(run: collections.abc.Mapping[str, object]) -> RunUsage | None:
    trace = run.get("tracePath")
    if not isinstance(trace, str) or not trace or not pathlib.Path(trace).exists():
        return None
    return trace_usage(pathlib.Path(trace))


def _completed_usage(run: collections.abc.Mapping[str, object]) -> RunUsage | None:
    """Return the usage of a run whose agent finished its turn, else ``None``.

    A run the eval reports as timed out still finished when its trace has a result:
    a background task such as ``bonsai await`` keeps headless ``claude`` running after
    the turn ends, until the eval kills it.
    """
    usage = _usage(run)
    error = run.get("error")
    if usage is None or (error and not str(error).startswith("timed out")):
        return None
    return usage


def _passed(run: collections.abc.Mapping[str, object]) -> bool:
    """Return whether a finished run passed; a timed-out one by its graders' verdicts."""
    if not run.get("error"):
        return run.get("passed") is True
    graders = [_mapping(g) for g in _sequence(run.get("graders", []))]
    return bool(graders) and all(g["passed"] is True for g in graders)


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


if __name__ == "__main__":
    main()
