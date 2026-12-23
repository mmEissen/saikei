"""Micro-test a wording change: samples with and without the guidance.

Each sample runs ``claude -p`` in a mocked bonsai project with the patched plugin.

See ``evals/README.md`` for how to use it.
"""

import collections.abc
import concurrent.futures
import contextlib
import dataclasses
import datetime
import json
import math
import os
import pathlib
import queue
import re
import shlex
import shutil
import signal
import sqlite3
import statistics
import subprocess
import tempfile
import threading
import time
import typing
import uuid

import click
import pydantic
import pydantic.dataclasses
import pydantic_core
import sqlalchemy
import yaml

from saikei import core, db, models, prices, transcript

PLUGIN = pathlib.Path("src/saikei/claude_plugin")
"""The plugin, relative to the repository root."""


class CaseError(Exception):
    """A micro-test case that cannot run."""


On = typing.Literal["reply", "commands", "main", "subagent", "tree"]
"""What a check matches: the agent's text and commands, each Bash command alone (of the
main thread and subagents, of the main thread only, or of subagents only), or the tree
after the sample."""


@pydantic.dataclasses.dataclass(frozen=True, config=pydantic.ConfigDict(extra="forbid"))
class Check:
    """A flag or an expect: a regex and what it matches; in a case file a bare regex or
    a mapping ``{pattern, on}``."""

    pattern: re.Pattern[str]
    on: On = "reply"


@dataclasses.dataclass(frozen=True)
class Case:
    """A micro-test case, loaded from ``evals/micro/<name>.yaml``."""

    name: str
    description: str
    guidance: str
    """The text under test; occurs exactly once in the plugin."""
    phrasings: dict[str, str]
    prompt: str
    flags: dict[str, Check]
    expect: dict[str, Check]
    scaffold: str
    """Shell that builds the mocked project."""
    answer: str = "accept"
    """How proposals are answered: ``accept``, ``reject:REASON`` or ``none``."""
    tools: list[str] = dataclasses.field(default_factory=list[str])
    """Built-in tools the agent gets besides Bash, Skill and Read, e.g. ``Agent``."""
    sample_max_usd: float | None = None
    """The budget of one sample; ``None`` takes ``--sample-max-usd``."""


def _check_fields(check: object) -> object:
    if isinstance(check, str):
        return {"pattern": check}
    if isinstance(check, dict):
        fields = typing.cast("dict[object, object]", check)
        return {"on" if key is True else key: field for key, field in fields.items()}
    return check


class CaseFile(pydantic.BaseModel):
    """The fields of a case YAML file."""

    model_config = pydantic.ConfigDict(extra="forbid")

    description: str
    guidance: str
    prompt: str
    phrasings: dict[str, str] = {}
    flags: dict[str, Check] = {}
    expect: dict[str, Check] = {}
    scaffold: str
    answer: str = "accept"
    tools: list[str] = []
    sample_max_usd: float | None = pydantic.Field(None, gt=0)

    @pydantic.field_validator("tools")
    @classmethod
    def _check_tools(cls, value: list[str]) -> list[str]:
        for tool in value:
            if not re.fullmatch(r"[A-Za-z]+", tool) or tool == "Bash":
                raise ValueError(
                    f"{tool!r} is not a bare built-in tool name other than Bash"
                )
        return value

    @pydantic.field_validator("guidance")
    @classmethod
    def _strip_guidance(cls, value: str) -> str:
        return value.strip()

    @pydantic.field_validator("flags", "expect", mode="before")
    @classmethod
    def _bare_patterns(cls, value: object) -> object:
        """Read a bare regex as ``{pattern}``, and YAML's ``on`` key, which it loads as
        ``True``, as ``"on"``."""
        if not isinstance(value, dict):
            return value
        checks = typing.cast("dict[str, object]", value)
        return {name: _check_fields(check) for name, check in checks.items()}

    @pydantic.field_validator("phrasings")
    @classmethod
    def _check_phrasings(cls, value: dict[str, str]) -> dict[str, str]:
        for fixed in ("with", "without"):
            if fixed in value:
                raise ValueError(f"a phrasing cannot be named {fixed}")
        return {name: text.strip() for name, text in value.items()}

    @pydantic.field_validator("answer")
    @classmethod
    def _check_answer(cls, value: str) -> str:
        if value in ("accept", "none") or value.removeprefix("reject:") not in (
            "",
            value,
        ):
            return value
        raise ValueError("answer must be accept, reject:REASON or none")


def guidance_file(plugin: pathlib.Path, guidance: str) -> pathlib.Path:
    """Return the one file below ``plugin`` that holds ``guidance``.

    Raises
    ------
    CaseError
        If no file holds it, or it occurs more than once across the files.
    """
    found: list[pathlib.Path] = []
    for path in sorted(plugin.rglob("*")):
        if path.is_file():
            try:
                found += [path] * path.read_text().count(guidance)
            except UnicodeDecodeError:
                continue
    if not found:
        raise CaseError("guidance not found in the plugin")
    if len(found) > 1:
        raise CaseError(f"guidance occurs {len(found)} times in the plugin")
    return found[0]


def patch_plugin(
    source: pathlib.Path, dest: pathlib.Path, guidance: str, replacement: str
) -> None:
    """Copy the plugin at ``source`` to ``dest`` with ``guidance`` replaced.

    Raises
    ------
    CaseError
        If the guidance does not occur exactly once in the plugin.
    """
    shutil.copytree(source, dest)
    path = guidance_file(dest, guidance)
    path.write_text(path.read_text().replace(guidance, replacement))


def _problem(problem: pydantic_core.ErrorDetails) -> str:
    where = ".".join(str(part) for part in problem["loc"])
    return f"{where}: {problem['msg']}" if where else problem["msg"]


def load_case(path: pathlib.Path, root: pathlib.Path) -> Case:
    """Load and check a case; the guidance must occur once in the plugin below
    ``root``."""
    try:
        file = CaseFile.model_validate(yaml.safe_load(path.read_text()))
    except pydantic.ValidationError as error:
        problems = "; ".join(_problem(problem) for problem in error.errors())
        raise CaseError(f"{path.name}: {problems}") from None
    try:
        guidance_file(root / PLUGIN, file.guidance)
    except CaseError as error:
        raise CaseError(f"{path.name}: {error}") from None
    return Case(
        name=path.stem,
        description=file.description,
        guidance=file.guidance,
        phrasings=file.phrasings,
        prompt=file.prompt,
        flags=file.flags,
        expect=file.expect,
        scaffold=file.scaffold,
        answer=file.answer,
        tools=file.tools,
        sample_max_usd=file.sample_max_usd,
    )


def replacements(case: Case) -> dict[str, str]:
    """Return the text in place of the guidance per arm: ``with``, ``without``, then each
    phrasing."""
    return {"with": case.guidance, "without": "", **case.phrasings}


LINE_LIMIT = 200
"""Characters of a matched line the report shows."""


@dataclasses.dataclass(frozen=True)
class Match:
    """One flag match in a reply: the line where the match starts."""

    flag: str
    line: str


@dataclasses.dataclass(frozen=True)
class Evidence:
    """What the checks of a sample match."""

    reply: str
    """The agent's text and its calls, not tool output."""
    commands: list[str] = dataclasses.field(default_factory=list[str])
    """Each Bash command the agent and its subagents ran."""
    tree: str = ""
    """The tree after the sample (``tree_text``)."""
    main: list[str] = dataclasses.field(default_factory=list[str])
    """Each Bash command the main thread ran."""
    subagent: list[str] = dataclasses.field(default_factory=list[str])
    """Each Bash command a subagent ran."""

    def texts(self, on: On) -> list[str]:
        """Return the texts a check ``on`` matches, each alone."""
        if on == "commands":
            return self.commands
        if on == "main":
            return self.main
        if on == "subagent":
            return self.subagent
        if on == "tree":
            return [self.tree]
        return [self.reply]


def find_matches(
    evidence: Evidence,
    flags: collections.abc.Mapping[str, Check],
    expect: collections.abc.Mapping[str, Check] | None = None,
) -> list[Match]:
    """Return every match of every flag, flag by flag, then ``missing:NAME`` for each
    expect that matches none of its texts."""
    matches: list[Match] = []
    for flag, check in flags.items():
        for text in evidence.texts(check.on):
            for found in check.pattern.finditer(text):
                start = text.rfind("\n", 0, found.start()) + 1
                end = text.find("\n", found.start())
                line = text[start : end if end != -1 else len(text)].strip()
                matches.append(Match(flag, line[:LINE_LIMIT]))
    for name, check in (expect or {}).items():
        if not any(check.pattern.search(text) for text in evidence.texts(check.on)):
            matches.append(Match(f"missing:{name}", ""))
    return matches


@dataclasses.dataclass(frozen=True)
class Tokens:
    """The model of a sample and its tokens; ``input`` counts no cache reads or
    writes."""

    model: str = ""
    input: int = 0
    cache_read: int = 0
    cache_write: int = 0
    output: int = 0


@dataclasses.dataclass(frozen=True)
class Sample:
    """One sample of one arm."""

    arm: str
    n: int
    text: str
    cost_usd: float
    errored: bool
    matches: list[Match]
    stream: list[str] = dataclasses.field(default_factory=list[str])
    """The sample's stream-json lines."""
    tokens: Tokens = Tokens()
    tree: str = ""
    error: str = ""
    """Why the sample errored; empty if it did not."""


def _counted(sample: Sample) -> bool:
    """Whether a sample counts in its arm: it did not error, or it matched before."""
    return not sample.errored or bool(sample.matches)


def fisher_p(a_flagged: int, a_n: int, b_flagged: int, b_n: int) -> float | None:
    """Return the two-sided Fisher exact p of two flagged counts, ``None`` if a group
    is empty."""
    if not a_n or not b_n:
        return None
    flagged = a_flagged + b_flagged
    total = a_n + b_n

    def probability(k: int) -> float:
        return (
            math.comb(a_n, k) * math.comb(b_n, flagged - k) / math.comb(total, flagged)
        )

    observed = probability(a_flagged)
    low, high = max(0, flagged - b_n), min(a_n, flagged)
    return min(
        1.0,
        sum(
            p
            for p in map(probability, range(low, high + 1))
            if p <= observed * (1 + 1e-9)
        ),
    )


def ran_models(samples: collections.abc.Iterable[Sample]) -> str:
    """Return the models the samples ran on, as recorded in their streams; not
    ``<synthetic>``, the model of a message Claude Code makes up, e.g. for an API
    error."""
    names = sorted(
        {
            sample.tokens.model
            for sample in samples
            if sample.tokens.model and sample.tokens.model != "<synthetic>"
        }
    )
    return ", ".join(names) or "unknown"


def _setup_error(samples: collections.abc.Sequence[Sample]) -> list[str]:
    """Return the first setup error of the samples, each line indented and cut at
    ``LINE_LIMIT``; empty without one."""
    for sample in samples:
        if sample.error.startswith("setup "):
            lines = sample.error.rstrip("\n").splitlines()
            return [
                f"setup error of {sample.arm}-{sample.n}:",
                *(f"  {line[:LINE_LIMIT]}".rstrip() for line in lines),
            ]
    return []


def report(
    samples: collections.abc.Sequence[Sample],
    arm_names: collections.abc.Sequence[str],
    planned: int,
) -> str:
    """Return the table per arm, the control verdict, and every match."""
    width = max(len("arm"), *(len(arm) for arm in arm_names))
    rows = [f"{'arm':<{width}}  flagged  matches    cost    errored  p"]
    control = [s for s in samples if s.arm == "without" and _counted(s)]
    flagged_control = sum(1 for sample in control if sample.matches)
    for arm in arm_names:
        of_arm = [sample for sample in samples if sample.arm == arm]
        good = [sample for sample in of_arm if _counted(sample)]
        counts = [len(sample.matches) for sample in good]
        flagged = f"{sum(1 for count in counts if count)}/{len(good)}"
        mean = statistics.fmean(counts) if counts else 0.0
        stdev = statistics.pstdev(counts) if counts else 0.0
        cost = sum(sample.cost_usd for sample in of_arm)
        errored = sum(1 for sample in of_arm if sample.errored)
        p = (
            None
            if arm == "without"
            else fisher_p(
                sum(1 for count in counts if count),
                len(good),
                flagged_control,
                len(control),
            )
        )
        shown = "" if p is None else f"{p:.3f}"
        rows.append(
            f"{arm:<{width}}  {flagged:<7}  {mean:.1f} ± {stdev:.1f}  ${cost:<6.2f}  "
            f"{errored:<7}  {shown}".rstrip()
        )
    rows.append("")
    rows.append(f"model: {ran_models(samples)}")
    if not control:
        rows.append("control: no samples")
    elif flagged_control:
        rows.append(f"control flagged {flagged_control}/{len(control)}")
    else:
        rows.append("control clean: nothing to fix")
    rows.append(
        "p: Fisher exact vs without; below 0.05 the difference is unlikely to be "
        "chance, else run more samples."
    )
    if len(samples) < planned:
        rows.append(f"ran {len(samples)} of {planned} samples (cost cap)")
    setup = _setup_error(sorted(samples, key=lambda s: (arm_names.index(s.arm), s.n)))
    if setup:
        rows += ["", *setup]
    matched = [sample for sample in samples if sample.matches]
    if matched:
        rows.append("")
    for sample in sorted(matched, key=lambda s: (arm_names.index(s.arm), s.n)):
        for match in sample.matches:
            rows.append(f"{sample.arm}-{sample.n}  {match.flag}  {match.line}".rstrip())
    return "\n".join(rows)


@dataclasses.dataclass(frozen=True)
class SummaryRow:
    """One case in the summary table."""

    case: str
    control: str
    best: str
    p: float | None
    cost: float
    model: str = "unknown"
    """The models the case's samples ran on (``ran_models``)."""


def summary_row(
    case: str, samples: collections.abc.Sequence[Sample], arm_names: list[str]
) -> SummaryRow:
    """Return the case's control verdict and its best non-control arm, the one with
    the lowest flagged rate."""
    control = [s for s in samples if s.arm == "without" and _counted(s)]
    flagged_control = sum(1 for sample in control if sample.matches)
    best: tuple[float, str, float | None] | None = None
    for arm in arm_names:
        if arm == "without":
            continue
        good = [s for s in samples if s.arm == arm and _counted(s)]
        if not good:
            continue
        flagged = sum(1 for sample in good if sample.matches)
        rate = flagged / len(good)
        if best is None or rate < best[0]:
            p = fisher_p(flagged, len(good), flagged_control, len(control))
            best = (rate, f"{arm} {flagged}/{len(good)}", p)
    return SummaryRow(
        case,
        f"{flagged_control}/{len(control)}" if control else "-",
        best[1] if best else "-",
        best[2] if best else None,
        sum(s.cost_usd for s in samples),
        ran_models(samples),
    )


def summary_table(rows: collections.abc.Sequence[SummaryRow]) -> str:
    """Return one line per case: control flagged, best arm, its p, cost."""
    width = max(len("case"), *(len(row.case) for row in rows))
    best = max(len("best arm"), *(len(row.best) for row in rows))
    lines = [f"{'case':<{width}}  control  {'best arm':<{best}}  p      cost"]
    for row in rows:
        p = "" if row.p is None else f"{row.p:.3f}"
        lines.append(
            f"{row.case:<{width}}  {row.control:<7}  {row.best:<{best}}  {p:<5}  "
            f"${row.cost:.2f}".rstrip()
        )
    lines.append(
        f"{'total':<{width}}  {'':<7}  {'':<{best}}  {'':<5}  "
        f"${sum(row.cost for row in rows):.2f}"
    )
    ran = sorted({name for row in rows for name in row.model.split(", ")})
    lines.append(f"model: {', '.join(ran)}")
    return "\n".join(lines)


def write_traces(
    folder: pathlib.Path, samples: collections.abc.Sequence[Sample], model: str | None
) -> None:
    """Write each sample's reply, stream and tree, and ``run.json``, into ``folder``."""
    folder.mkdir(parents=True)
    for result in samples:
        (folder / f"{result.arm}-{result.n}.md").write_text(result.text)
        if result.stream:
            (folder / f"{result.arm}-{result.n}.jsonl").write_text(
                "".join(result.stream)
            )
        if result.tree:
            (folder / f"{result.arm}-{result.n}.tree.txt").write_text(result.tree)
    (folder / "run.json").write_text(
        json.dumps(
            [
                {
                    "arm": s.arm,
                    "n": s.n,
                    "cost_usd": s.cost_usd,
                    "errored": s.errored,
                    "model": s.tokens.model,
                    "requested_model": model,
                    "input_tokens": s.tokens.input,
                    "cache_read_tokens": s.tokens.cache_read,
                    "cache_write_tokens": s.tokens.cache_write,
                    "output_tokens": s.tokens.output,
                }
                for s in samples
            ],
            indent=2,
        )
    )


DEFAULT_COST_PER_SAMPLE = 0.15
"""Cost of one sample when no earlier run of the case shows it."""
CACHE_ENV = {"CLAUDE_CODE_PROMPT_CACHE_TTL": "5m"}
"""Cache writes for 5 minutes, not 1 hour: a run is over in minutes, and a 1-hour
write costs 2× input, a 5-minute one 1.25×."""
GIT_ENV = {
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_COUNT": "2",
    "GIT_CONFIG_KEY_0": "core.excludesFile",
    "GIT_CONFIG_VALUE_0": os.devnull,
    "GIT_CONFIG_KEY_1": "core.attributesFile",
    "GIT_CONFIG_VALUE_1": os.devnull,
}
"""``git`` in a sample reads no global config, ignore or attributes file: the sandbox
denies the home folder, and ``git`` fails when it cannot read ``~/.gitconfig`` (and
warns for the others)."""


def tool_env(root: pathlib.Path) -> dict[str, str]:
    """Return the environment with the working tree's ``.venv/bin`` first on ``PATH``,
    without the calling Claude Code session's ``CLAUDE_CODE_SESSION_ID``."""
    env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CODE_SESSION_ID"}
    path = env.get("PATH", "")
    return {**env, "PATH": f"{root / '.venv' / 'bin'}{os.pathsep}{path}"}


def stop_process(process: subprocess.Popen[str]) -> None:
    """Stop ``process`` and every process in its group (it leads its own session)."""
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(process.pid, sig)
        except ProcessLookupError:
            break
        try:
            process.wait(5)
            break
        except subprocess.TimeoutExpired:
            continue


def answerer_command(root: pathlib.Path) -> list[str]:
    """Return the command of ``evals/answer_proposals.py``, the simulated user; with
    ``--seed`` it accepts the project's draft and exits."""
    python = str(root / ".venv" / "bin" / "python")
    return [python, str(root / "evals" / "answer_proposals.py")]


@contextlib.contextmanager
def prepare_project(
    folder: pathlib.Path,
    scaffold: str,
    answer: str,
    root: pathlib.Path,
    session_id: str,
    timeout: float | None = None,
) -> collections.abc.Generator[subprocess.Popen[str] | None]:
    """Build the mocked project in ``folder`` and answer its proposals while in context.

    Runs ``scaffold`` with ``bash -e``, ``$MICRO_SESSION_ID`` set to ``session_id`` (the
    session the agent will run as) and the ``micro`` function (``micro.py scaffold``);
    accepts the draft it left, then starts
    ``evals/answer_proposals.py`` with ``answer``; ``none`` starts nothing. Yields the
    answerer, stopped on exit.

    Raises
    ------
    subprocess.CalledProcessError
        If the scaffold or the seeding fails.
    subprocess.TimeoutExpired
        If the scaffold or the seeding takes longer than ``timeout`` seconds each.
    """
    env = tool_env(root)
    python = str(root / ".venv" / "bin" / "python")
    script = str(root / "scripts" / "micro.py")
    helpers = (
        f'micro() {{ {shlex.quote(python)} {shlex.quote(script)} scaffold "$@"; }}\n'
    )
    for cmd in (
        ["bash", "-e", "-c", helpers + scaffold],
        [*answerer_command(root), "--seed"],
    ):
        subprocess.run(
            cmd,
            cwd=folder,
            env={**env, "MICRO_SESSION_ID": session_id},
            capture_output=True,
            text=True,
            check=True,
            timeout=timeout,
        )
    if answer == "none":
        yield None
        return
    process = subprocess.Popen(
        answerer_command(root),
        cwd=folder,
        env={**env, "EVAL_PROPOSAL_ANSWER": answer},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        text=True,
        start_new_session=True,
    )
    try:
        yield process
    finally:
        stop_process(process)


@dataclasses.dataclass(frozen=True)
class Step:
    """One step of an agent's turn: its text, or a tool call and its output."""

    text: str
    """The agent's text, or the call: a Bash command, else the tool and its input."""
    tool: str = ""
    """The tool's name; empty for the agent's text."""
    output: str = ""
    agent: str = ""
    """The ID of the Agent call whose subagent took the step; empty for the main
    thread."""


@dataclasses.dataclass(frozen=True)
class Transcript:
    """What a mocked sample did, read from its stream-json events."""

    steps: list[Step]
    cost_usd: float
    finished: bool
    """Whether the ``result`` event came."""
    error: str = ""
    """Why the sample failed; empty if it did not."""
    tokens: Tokens = Tokens()
    tree: str = ""
    """The tree after the sample (``tree_text``); empty if setup failed."""


class _Usage(pydantic.BaseModel):
    input_tokens: int = 0
    cache_creation_input_tokens: int = 0
    cache_read_input_tokens: int = 0
    output_tokens: int = 0
    cache_creation: dict[str, int | None] = {}


class _Block(pydantic.BaseModel):
    type: str
    text: str = ""
    id: str = ""
    name: str = ""
    input: dict[str, object] = {}
    tool_use_id: str = ""
    content: str | list[_Block] = ""


class _Message(pydantic.BaseModel):
    id: str = ""
    model: str = ""
    content: str | list[_Block] = ""
    usage: _Usage | None = None


class _ModelUsage(pydantic.BaseModel):
    input_tokens: int = pydantic.Field(0, alias="inputTokens")
    output_tokens: int = pydantic.Field(0, alias="outputTokens")
    cache_read_input_tokens: int = pydantic.Field(0, alias="cacheReadInputTokens")
    cache_creation_input_tokens: int = pydantic.Field(
        0, alias="cacheCreationInputTokens"
    )
    cost_usd: float = pydantic.Field(0.0, alias="costUSD")


class _Event(pydantic.BaseModel):
    type: str = ""
    subtype: str = ""
    message: _Message | None = None
    is_error: bool = False
    total_cost_usd: float | None = None
    result: str = ""
    model_usage: dict[str, _ModelUsage] = pydantic.Field({}, alias="modelUsage")
    parent_tool_use_id: str | None = None


def _main_tokens(usage: dict[str, _ModelUsage]) -> Tokens | None:
    """Return the tokens of the model that cost most; ``None`` without usage."""
    if not usage:
        return None
    model, counts = max(usage.items(), key=lambda item: item[1].cost_usd)
    return Tokens(
        model,
        counts.input_tokens,
        counts.cache_read_input_tokens,
        counts.cache_creation_input_tokens,
        counts.output_tokens,
    )


def _message_tokens(messages: collections.abc.Iterable[_Message]) -> Tokens:
    """Return the summed tokens of ``messages``, with the model of the last one."""
    tokens = Tokens()
    for message in messages:
        usage = message.usage or _Usage()
        tokens = Tokens(
            message.model or tokens.model,
            tokens.input + usage.input_tokens,
            tokens.cache_read + usage.cache_read_input_tokens,
            tokens.cache_write + usage.cache_creation_input_tokens,
            tokens.output + usage.output_tokens,
        )
    return tokens


def _event(line: str) -> _Event | None:
    try:
        return _Event.model_validate_json(line)
    except pydantic.ValidationError:
        return None


def _message_cost(message: _Message) -> float:
    usage = message.usage or _Usage()
    counts = transcript.Usage(
        input=usage.input_tokens,
        cache_creation=usage.cache_creation_input_tokens,
        cache_read=usage.cache_read_input_tokens,
        output=usage.output_tokens,
        cache_creation_1h=usage.cache_creation.get("ephemeral_1h_input_tokens") or 0,
    )
    stamp = datetime.datetime.min
    cost = prices.message_cost(
        transcript.Message(message.id, stamp, counts, message.model)
    )
    return cost or 0.0


def _call(block: _Block) -> str:
    command = block.input.get("command")
    if block.name == "Bash" and isinstance(command, str):
        return command
    return f"{block.name} {json.dumps(block.input)}"


def _output(content: str | list[_Block]) -> str:
    if isinstance(content, str):
        return content
    return "\n".join(block.text for block in content if block.type == "text")


def read_stream(lines: collections.abc.Iterable[str]) -> Transcript:
    """Read stream-json events into what the agent and its subagents wrote and ran.

    Without a ``result`` event the cost is summed from the messages' usage, each message
    counted once with its last usage (streamed events repeat it, growing); so are the
    tokens without the result's ``modelUsage``.
    """
    steps: list[Step] = []
    calls: dict[str, int] = {}
    costs: dict[str, float] = {}
    messages: dict[str, _Message] = {}
    result: _Event | None = None
    for line in lines:
        event = _event(line)
        if event is None:
            continue
        if event.type == "result":
            result = event
            break
        if event.message is None:
            continue
        if event.type == "assistant":
            costs[event.message.id] = _message_cost(event.message)
            messages[event.message.id] = event.message
        if isinstance(event.message.content, str):
            continue
        agent = event.parent_tool_use_id or ""
        for block in event.message.content:
            if event.type == "assistant" and block.type == "text" and block.text:
                steps.append(Step(block.text, agent=agent))
            elif event.type == "assistant" and block.type == "tool_use":
                calls[block.id] = len(steps)
                steps.append(Step(_call(block), block.name, agent=agent))
            elif block.type == "tool_result" and block.tool_use_id in calls:
                index = calls[block.tool_use_id]
                steps[index] = dataclasses.replace(
                    steps[index], output=_output(block.content)
                )
    summed = _message_tokens(messages.values())
    if result is None:
        return Transcript(steps, sum(costs.values()), False, "no result event", summed)
    cost = (
        sum(costs.values()) if result.total_cost_usd is None else result.total_cost_usd
    )
    error = (result.result or result.subtype or "error") if result.is_error else ""
    tokens = _main_tokens(result.model_usage) or summed
    return Transcript(steps, cost, True, error, tokens)


def flag_text(result: Transcript) -> str:
    """Return what the flags match: the agent's text and its calls, not tool output."""
    return "\n".join(step.text for step in result.steps)


def evidence(result: Transcript) -> Evidence:
    """Return what the checks of a sample match."""
    bash = [step for step in result.steps if step.tool == "Bash"]
    return Evidence(
        flag_text(result),
        [step.text for step in bash],
        result.tree,
        [step.text for step in bash if not step.agent],
        [step.text for step in bash if step.agent],
    )


TREE_COMMANDS = (["list", "--all"], ["compost"])
"""The ``bonsai`` commands whose output ``tree_text`` shows."""


def _proposals(project: pathlib.Path, after: int) -> list[tuple[int, str, str]]:
    try:
        path = db.find_database(project)
    except db.ProjectNotFoundError:
        return []
    with contextlib.closing(sqlite3.connect(path)) as connection:
        rows = connection.execute(
            "SELECT id, status, summaries FROM proposal WHERE id > ? ORDER BY id",
            (after,),
        ).fetchall()
    return [
        (proposal_id, status, summary)
        for proposal_id, status, summaries in rows
        for summary in json.loads(summaries)
    ]


def last_proposal(project: pathlib.Path) -> int:
    """Return the ID of the project's newest proposal; 0 without one or a project."""
    try:
        path = db.find_database(project)
    except db.ProjectNotFoundError:
        return 0
    with contextlib.closing(sqlite3.connect(path)) as connection:
        (newest,) = connection.execute("SELECT max(id) FROM proposal").fetchone()
    return newest or 0


def tree_text(project: pathlib.Path, root: pathlib.Path, after: int) -> str:
    """Return the tree of the project: ``bonsai list --all``, ``bonsai compost``, and each
    change of the proposals after ID ``after`` as ``#ID STATUS: SUMMARY``."""
    parts: list[str] = []
    for args in TREE_COMMANDS:
        out = subprocess.run(
            ["bonsai", *args],
            cwd=project,
            env=tool_env(root),
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        parts.append(f"$ bonsai {shlex.join(args)}\n{out.stdout}{out.stderr}")
    changes = [
        f"#{proposal_id} {status}: {summary}\n"
        for proposal_id, status, summary in _proposals(project, after)
    ]
    parts.append("Proposals:\n" + "".join(changes) if changes else "Proposals: none\n")
    return "\n".join(parts)


def render(result: Transcript) -> str:
    """Return the trace as markdown: the agent's text, each call and its output; a
    heading marks where steps of a subagent start, and where the main thread's resume."""
    parts: list[str] = []
    if result.error:
        parts.append(f"**Errored:** {result.error}")
    agent = ""
    for step in result.steps:
        if step.agent != agent:
            parts.append(
                f"**Subagent {step.agent}:**" if step.agent else "**Main thread:**"
            )
            agent = step.agent
        if not step.tool:
            parts.append(step.text)
            continue
        call = f"$ {step.text}" if step.tool == "Bash" else step.text
        parts.append(f"````\n{call}\n{step.output}".rstrip() + "\n````")
    return "\n\n".join(parts) + "\n"


def _python_home(root: pathlib.Path) -> list[pathlib.Path]:
    """Return the base Python install of the working tree's ``.venv``; empty without
    one."""
    try:
        config = (root / ".venv" / "pyvenv.cfg").read_text()
    except OSError:
        return []
    for line in config.splitlines():
        key, _, value = line.partition("=")
        if key.strip() == "home":
            return [pathlib.Path(value.strip()).parent]
    return []


def sandbox_settings(
    root: pathlib.Path,
    unwritable: collections.abc.Sequence[pathlib.Path] = (),
    unreadable: collections.abc.Sequence[pathlib.Path] = (),
) -> dict[str, object]:
    """Return the settings of a mocked sample: Bash runs in Claude Code's sandbox, so a
    command the allow rules let through (``bonsai list; touch ~/x``) writes only in the
    project and not to ``unwritable``, reaches no network, and reads in the home folder
    only what ``bonsai`` needs: the working tree's ``.venv`` and ``src`` and the base
    Python; nothing in ``unreadable``. The sandbox limits only Bash, so deny rules keep
    the Read tool out of the home folder and ``unreadable``."""
    readable = [root / ".venv", root / "src", *_python_home(root)]
    return {
        "permissions": {
            "deny": ["Read(~/**)", *(f"Read(/{path}/**)" for path in unreadable)]
        },
        "sandbox": {
            "enabled": True,
            "failIfUnavailable": True,
            "allowUnsandboxedCommands": False,
            "autoAllowBashIfSandboxed": False,
            "network": {"allowedDomains": []},
            "filesystem": {
                "denyRead": [str(pathlib.Path.home()), *map(str, unreadable)],
                "allowRead": [str(path) for path in readable],
                "denyWrite": [str(path) for path in unwritable],
            },
        },
    }


def mocked_command(
    plugin: pathlib.Path,
    model: str | None,
    budget_usd: float,
    session_id: str,
    tools: collections.abc.Sequence[str] = (),
    settings: collections.abc.Mapping[str, object] | None = None,
) -> list[str]:
    """Return the ``claude -p`` command of a mocked sample; ``tools`` are added to Bash,
    Skill and Read, and allowed."""
    cmd = [
        "claude", "-p", "--session-id", session_id,
        "--setting-sources", "project", "--strict-mcp-config",
        "--plugin-dir", str(plugin), "--tools", ",".join(["Bash", "Skill", "Read", *tools]),
        "--allowedTools", "Bash(bonsai *)", "Skill", "Read", *tools,
        "--settings", json.dumps(settings or {}),
        "--exclude-dynamic-system-prompt-sections",
        "--output-format", "stream-json", "--verbose", "--no-session-persistence",
        "--max-budget-usd", f"{budget_usd}",
    ]  # fmt: skip
    if model:
        cmd += ["--model", model]
    return cmd


def _is_result(line: str) -> bool:
    event = _event(line)
    return event is not None and event.type == "result"


def _pump(lines: collections.abc.Iterable[str], out: queue.Queue[str | None]) -> None:
    for line in lines:
        out.put(line)
    out.put(None)


def _tree(project: pathlib.Path, root: pathlib.Path, after: int) -> str:
    """Return ``tree_text``, or ``tree failed: REASON`` if taking it fails."""
    try:
        return tree_text(project, root, after)
    except (subprocess.SubprocessError, sqlite3.Error, OSError, ValueError) as error:
        return f"tree failed: {error}"


def mocked_sample(
    case: Case,
    replacement: str,
    model: str | None,
    budget_usd: float,
    timeout: float,
    root: pathlib.Path,
) -> tuple[Transcript, list[str]]:
    """Run one mocked sample; return what it did and its raw stream-json lines.

    The sample stops at the ``result`` event (a background ``bonsai commit`` keeps
    headless ``claude`` alive after its turn) or after ``timeout`` seconds, which errors
    it. A failing scaffold errors it too, with the scaffold's output as the reason. The
    agent runs as a new session ID, which the scaffold gets as ``$MICRO_SESSION_ID``.
    The tree is taken before the answerer stops; if that fails, the tree is ``tree
    failed: REASON`` and the sample keeps what the agent did.
    """
    with tempfile.TemporaryDirectory() as tmp:
        plugin = pathlib.Path(tmp).resolve() / "plugin"
        project = pathlib.Path(tmp).resolve() / "project"
        project.mkdir()
        patch_plugin(root / PLUGIN, plugin, case.guidance, replacement)
        session_id = str(uuid.uuid4())
        try:
            with prepare_project(
                project, case.scaffold, case.answer, root, session_id, timeout
            ):
                try:
                    after: int | str = last_proposal(project)
                except sqlite3.Error as error:
                    after = f"tree failed: {error}"
                result, lines = _claude(
                    case.prompt,
                    plugin,
                    project,
                    mocked_command(
                        plugin,
                        model,
                        budget_usd,
                        session_id,
                        case.tools,
                        sandbox_settings(
                            root, [plugin, project / ".claude"], [project / ".claude"]
                        ),
                    ),
                    timeout,
                    root,
                )
                tree = after if isinstance(after, str) else _tree(project, root, after)
            return dataclasses.replace(result, tree=tree), lines
        except subprocess.CalledProcessError as error:
            reason = f"setup failed: {error.cmd}\n{error.stdout}{error.stderr}"
            return Transcript([], 0.0, False, reason), []
        except subprocess.TimeoutExpired as error:
            reason = f"setup timed out: {error.cmd}\n{error.stdout}{error.stderr}"
            return Transcript([], 0.0, False, reason), []


def _claude(
    prompt: str,
    plugin: pathlib.Path,
    project: pathlib.Path,
    cmd: list[str],
    timeout: float,
    root: pathlib.Path,
) -> tuple[Transcript, list[str]]:
    process = subprocess.Popen(
        cmd,
        cwd=project,
        env={
            **tool_env(root),
            **CACHE_ENV,
            **GIT_ENV,
            "SAIKEI_PLUGIN_DIR": str(plugin),
        },
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        start_new_session=True,
    )
    assert process.stdin is not None and process.stdout is not None
    events: queue.Queue[str | None] = queue.Queue()
    reader = threading.Thread(target=_pump, args=(process.stdout, events), daemon=True)
    reader.start()
    deadline = time.monotonic() + timeout
    lines: list[str] = []
    timed_out = False
    try:
        try:
            process.stdin.write(prompt)
            process.stdin.close()
        except BrokenPipeError:
            pass
        while True:
            try:
                line = events.get(timeout=max(deadline - time.monotonic(), 0))
            except queue.Empty:
                timed_out = True
                break
            if line is None:
                break
            lines.append(line)
            if _is_result(line):
                break
    finally:
        stop_process(process)
        reader.join(5)
        process.stdout.close()
    result = read_stream(lines)
    if timed_out:
        result = dataclasses.replace(result, error=f"timed out after {timeout:g} s")
    return result, lines


def repo_root() -> pathlib.Path:
    """Return the root of the git repository around the current folder."""
    out = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
        check=True,
    )
    return pathlib.Path(out.stdout.strip())


def _same_model(run: dict[str, typing.Any], model: str | None) -> bool:
    """Whether a ``run.json`` sample ran with ``model``: the same ``--model``, or a
    model ID that is ``model`` or holds it as a part (``haiku``)."""
    if run.get("requested_model") == model:
        return True
    recorded = run.get("model")
    if model is None or not isinstance(recorded, str):
        return False
    return model in (recorded, *recorded.split("-"))


def latest_cost(traces: pathlib.Path, case: str, model: str | None) -> float | None:
    """Return the mean sample cost of the case's newest run with ``model``, if there is
    one."""
    name = re.compile(rf"micro-\d{{4}}-\d{{2}}-\d{{2}}-\d{{6}}-{re.escape(case)}")
    folders = sorted(
        folder
        for folder in traces.glob("micro-*")
        if name.fullmatch(folder.name) and (folder / "run.json").is_file()
    )
    for folder in reversed(folders):
        runs = json.loads((folder / "run.json").read_text())
        costs = [
            float(run["cost_usd"])
            for run in runs
            if not run["errored"] and _same_model(run, model)
        ]
        if costs:
            return statistics.fmean(costs)
    return None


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


def _select(
    cases: tuple[str, ...], every: bool, root: pathlib.Path
) -> list[tuple[Case, dict[str, str]]]:
    """Return the selected cases with their arms: every case of ``evals/micro/``, or
    the named ones."""
    if every == bool(cases):
        raise click.UsageError("give CASE arguments or --all, not both and not neither")
    if every:
        names = sorted(path.stem for path in (root / "evals" / "micro").glob("*.yaml"))
        if not names:
            raise click.UsageError("no cases in evals/micro/")
    else:
        names = list(cases)
    unique: dict[str, Case] = {}
    for name in names:
        case = _load(name, root)
        unique.setdefault(case.name, case)
    return [(case, replacements(case)) for case in unique.values()]


@click.group()
def main() -> None:
    """Micro-test a wording change (see evals/README.md)."""


_cases_argument = click.argument("cases", nargs=-1)
_all_option = click.option(
    "--all", "every", is_flag=True, help="Every case in evals/micro/."
)
_runs_option = click.option(
    "--runs", default=5, show_default=True, help="Samples per arm."
)
UNEXPECTED = "unexpected"
"""How the error of a sample whose worker raised starts."""
DEFAULT_MODEL = "claude-opus-5-5"
"""The model users mostly run."""
_model_option = click.option(
    "--model", default=DEFAULT_MODEL, show_default=True, help="Model for the samples."
)


@main.command()
@_cases_argument
@_all_option
@_runs_option
@_model_option
def estimate(cases: tuple[str, ...], every: bool, runs: int, model: str) -> None:
    """Print the expected cost of a run."""
    root = repo_root()
    selected = _select(cases, every, root)
    grand = 0.0
    for loaded, systems in selected:
        count = len(systems)
        per = latest_cost(root / "evals" / "traces", loaded.name, model)
        total = estimate_usd(count, runs, per)
        grand += total
        source = "default" if per is None else "latest run"
        per_text = DEFAULT_COST_PER_SAMPLE if per is None else per
        prefix = f"{loaded.name}: " if len(selected) > 1 else ""
        click.echo(
            f"{prefix}{count} arms × {runs} runs × ${per_text:.3f} ({source}) "
            f"= ${total:.2f}"
        )
    if len(selected) > 1:
        click.echo(f"total ${grand:.2f}")


@main.command()
@_cases_argument
@_all_option
@_runs_option
@click.option(
    "--max-cost-usd",
    type=float,
    required=True,
    help=(
        "Total cap. A sample starts only if its budget and those of the samples "
        "running fit under it: a reservation, since a sample can overshoot its "
        "budget by one API call."
    ),
)
@_model_option
@click.option("--jobs", default=4, show_default=True, help="Samples in parallel.")
@click.option(
    "--sample-max-usd",
    default=0.30,
    show_default=True,
    help="Budget of one sample (claude --max-budget-usd).",
)
@click.option(
    "--timeout",
    default=180.0,
    show_default=True,
    help="Seconds before a sample is stopped and counted as errored.",
)
def run(
    cases: tuple[str, ...],
    every: bool,
    runs: int,
    max_cost_usd: float,
    model: str,
    jobs: int,
    sample_max_usd: float,
    timeout: float,
) -> None:
    """Sample every arm of the cases, print the summary and the reports, keep the
    replies."""
    root = repo_root()
    selected = _select(cases, every, root)
    if max_cost_usd < sample_max_usd and any(
        loaded.sample_max_usd is None for loaded, _ in selected
    ):
        raise click.UsageError(
            f"--max-cost-usd {max_cost_usd:g} is below --sample-max-usd "
            f"{sample_max_usd:g}: no sample could start"
        )
    budgets = [loaded.sample_max_usd or sample_max_usd for loaded, _ in selected]
    for (loaded, _), budget in zip(selected, budgets, strict=True):
        if loaded.sample_max_usd and max_cost_usd < budget:
            raise click.UsageError(
                f"--max-cost-usd {max_cost_usd:g} is below sample_max_usd "
                f"{budget:g} of {loaded.name}: no sample of it could start"
            )
    # Sample number first, then case, so a run stopped by the cap leaves the arms
    # balanced within and across cases.
    planned = [
        (index, arm, n)
        for n in range(1, runs + 1)
        for index, (_, systems) in enumerate(selected)
        for arm in systems
    ]
    samples: list[list[Sample]] = [[] for _ in selected]
    spent = 0.0
    warm: set[tuple[int, str]] = set()

    def collect(
        done: collections.abc.Iterable[concurrent.futures.Future[tuple[int, Sample]]],
    ) -> None:
        nonlocal spent
        for future in done:
            index, result = future.result()
            samples[index].append(result)
            spent += result.cost_usd
            warm.add((index, result.arm))

    def one(index: int, arm: str, n: int) -> tuple[int, Sample]:
        loaded, systems = selected[index]
        stream: list[str] = []
        try:
            result, stream = mocked_sample(
                loaded, systems[arm], model, budgets[index], timeout, root
            )
            errored = bool(result.error)
            matches = find_matches(
                evidence(result), loaded.flags, None if errored else loaded.expect
            )
            text = render(result)
        except Exception as error:  # noqa: BLE001
            reason = f"{UNEXPECTED} {type(error).__name__}: {error}"
            result = Transcript([], 0.0, False, reason)
            errored, matches, text = True, [], render(result)
        return index, Sample(
            arm,
            n,
            text,
            result.cost_usd,
            errored,
            matches,
            stream,
            result.tokens,
            result.tree,
            result.error,
        )

    reserved: dict[concurrent.futures.Future[tuple[int, Sample]], float] = {}

    def fits(budget: float, running: collections.abc.Iterable[float]) -> bool:
        return spent + sum(running) + budget <= max_cost_usd

    with concurrent.futures.ThreadPoolExecutor(jobs) as pool:
        pending: set[concurrent.futures.Future[tuple[int, Sample]]] = set()
        for index, arm, n in planned:
            budget = budgets[index]
            while pending and (
                len(pending) >= jobs
                or not fits(budget, (reserved[f] for f in pending))
                or (n > 1 and (index, arm) not in warm)
            ):
                done, pending = concurrent.futures.wait(
                    pending, return_when=concurrent.futures.FIRST_COMPLETED
                )
                collect(done)
            if not fits(budget, ()):
                break
            future = pool.submit(one, index, arm, n)
            reserved[future] = budget
            pending.add(future)
        collect(concurrent.futures.as_completed(pending))
    stamp = datetime.datetime.now().strftime("%Y-%m-%d-%H%M%S")
    reports: list[str] = []
    rows: list[SummaryRow] = []
    for (loaded, systems), of_case in zip(selected, samples, strict=True):
        order = list(systems)
        of_case.sort(key=lambda s: (order.index(s.arm), s.n))
        folder = root / "evals" / "traces" / f"micro-{stamp}-{loaded.name}"
        write_traces(folder, of_case, model)
        rows.append(summary_row(loaded.name, of_case, order))
        reports.append(
            f"{loaded.name}: {loaded.description}\n\n"
            + report(of_case, order, runs * len(order))
            + f"\n\nReplies: {folder}"
        )
    if len(selected) > 1:
        click.echo(summary_table(rows) + "\n")
    click.echo("\n\n".join(reports))
    click.echo(f"\nSpent ${spent:.2f}.")
    raised = [
        f"{loaded.name} {sample.arm}-{sample.n}: {sample.error}"
        for (loaded, _), of_case in zip(selected, samples, strict=True)
        for sample in of_case
        if sample.error.startswith(UNEXPECTED)
    ]
    if raised:
        raise click.ClickException("samples raised:\n" + "\n".join(raised))


@main.group(hidden=True)
def scaffold() -> None:
    """Helpers for a case's scaffold, called there as ``micro``; run in the project."""


def _engine() -> sqlalchemy.Engine:
    return db.open_database(
        db.find_database(pathlib.Path.cwd()), actor=models.Actor.USER
    )


@scaffold.command()
def accept() -> None:
    """Accept the draft so far, as the user would; later branches can use its IDs."""
    subprocess.run(
        [*answerer_command(pathlib.Path(__file__).resolve().parent.parent), "--seed"],
        check=True,
    )


@scaffold.command("next-id")
@click.argument("branch_id", type=int)
def next_id(branch_id: int) -> None:
    """Make BRANCH_ID the ID of the next branch created."""
    path = db.find_database(pathlib.Path.cwd())
    with contextlib.closing(sqlite3.connect(path)) as connection, connection:
        updated = connection.execute(
            "UPDATE sqlite_sequence SET seq = ? WHERE name = 'branch'",
            (branch_id - 1,),
        ).rowcount
    if updated != 1:
        raise click.ClickException(
            f"next-id: no branch ID sequence in {path}; run bonsai init first"
        )


@scaffold.command()
@click.argument("branch_id", type=int)
@click.argument("session_id", default="")
def link(branch_id: int, session_id: str) -> None:
    """Link BRANCH_ID to SESSION_ID, by default the agent's ($MICRO_SESSION_ID), as the
    web UI does when it opens a session."""
    session = session_id or os.environ["MICRO_SESSION_ID"]
    core.link_session(_engine(), branch_id, session)


@scaffold.command()
@click.argument("branch_id", type=int)
def own(branch_id: int) -> None:
    """Mark BRANCH_ID owned, as the user does in the web UI."""
    core.set_owned(_engine(), branch_id, True)


if __name__ == "__main__":
    main()
