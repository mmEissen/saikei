"""Micro-test a wording change: samples with and without the guidance.

A case without ``scaffold`` runs single-shot; one with ``scaffold`` runs ``claude -p`` in
a mocked bonsai project with the patched plugin.

See ``evals/README.md`` for how to use it.
"""

import collections.abc
import concurrent.futures
import contextlib
import dataclasses
import datetime
import json
import os
import pathlib
import queue
import re
import shutil
import signal
import statistics
import subprocess
import tempfile
import threading
import time
import typing
import uuid

import click
import pydantic
import pydantic_core
import yaml

from saikei import prices, transcript

PLUGIN = pathlib.Path("src/saikei/claude_plugin")
"""The plugin, relative to the repository root."""


class CaseError(Exception):
    """A micro-test case that cannot run."""


@dataclasses.dataclass(frozen=True)
class Case:
    """A micro-test case, loaded from ``evals/micro/<name>.yaml``."""

    name: str
    description: str
    context: str
    """The context files, joined with an empty line; empty for a mocked case."""
    guidance: str
    """The text under test; occurs exactly once in ``context``, or in the plugin for a
    mocked case."""
    phrasings: dict[str, str]
    prompt: str
    flags: dict[str, re.Pattern[str]]
    scaffold: str | None = None
    """Shell that builds the mocked project; ``None`` runs the case single-shot."""
    answer: str = "accept"
    """How proposals are answered: ``accept``, ``reject:REASON`` or ``none``."""


class CaseFile(pydantic.BaseModel):
    """The fields of a case YAML file."""

    model_config = pydantic.ConfigDict(extra="forbid")

    description: str
    context: list[str] = []
    guidance: str
    prompt: str
    phrasings: dict[str, str] = {}
    flags: dict[str, re.Pattern[str]] = {}
    scaffold: str | None = None
    answer: str = "accept"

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

    @pydantic.field_validator("answer")
    @classmethod
    def _check_answer(cls, value: str) -> str:
        if value in ("accept", "none") or value.removeprefix("reject:") not in (
            "",
            value,
        ):
            return value
        raise ValueError("answer must be accept, reject:REASON or none")

    @pydantic.model_validator(mode="after")
    def _check_context(self) -> typing.Self:
        if self.scaffold is None and not self.context:
            raise ValueError("context is required without scaffold")
        if self.scaffold is not None and self.context:
            raise ValueError("context is not used with scaffold")
        return self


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
    """Load and check a case; context paths are relative to ``root``."""
    try:
        file = CaseFile.model_validate(yaml.safe_load(path.read_text()))
    except pydantic.ValidationError as error:
        problems = "; ".join(_problem(problem) for problem in error.errors())
        raise CaseError(f"{path.name}: {problems}") from None
    if file.scaffold is not None:
        try:
            guidance_file(root / PLUGIN, file.guidance)
        except CaseError as error:
            raise CaseError(f"{path.name}: {error}") from None
        return Case(
            name=path.stem,
            description=file.description,
            context="",
            guidance=file.guidance,
            phrasings=file.phrasings,
            prompt=file.prompt,
            flags=file.flags,
            scaffold=file.scaffold,
            answer=file.answer,
        )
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


def replacements(case: Case) -> dict[str, str]:
    """Return the text in place of the guidance per arm: ``with``, ``without``, then each
    phrasing."""
    return {"with": case.guidance, "without": "", **case.phrasings}


def arms(case: Case) -> dict[str, str]:
    """Return the system text per arm: ``with``, ``without``, then each phrasing."""
    return {
        name: case.context.replace(case.guidance, text)
        for name, text in replacements(case).items()
    }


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
    """One single-shot reply of one arm."""

    arm: str
    n: int
    text: str
    cost_usd: float
    errored: bool
    matches: list[Match]
    stream: list[str] = dataclasses.field(default_factory=list[str])
    """A mocked sample's stream-json lines."""
    tokens: Tokens = Tokens()


def _counted(sample: Sample) -> bool:
    """Whether a sample counts in its arm: it did not error, or it matched before."""
    return not sample.errored or bool(sample.matches)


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
        good = [sample for sample in of_arm if _counted(sample)]
        counts = [len(sample.matches) for sample in good]
        flagged = f"{sum(1 for count in counts if count)}/{len(good)}"
        mean = statistics.fmean(counts) if counts else 0.0
        stdev = statistics.pstdev(counts) if counts else 0.0
        cost = sum(sample.cost_usd for sample in of_arm)
        errored = sum(1 for sample in of_arm if sample.errored)
        rows.append(
            f"{arm:<{width}}  {flagged:<7}  {mean:.1f} ± {stdev:.1f}  ${cost:<6.2f}  {errored}"
        )
    control = [s for s in samples if s.arm == "without" and _counted(s)]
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
DEFAULT_MOCKED_COST_PER_SAMPLE = 0.15
"""Cost of one mocked sample when no earlier run of the case shows it."""
MAX_OUTPUT_TOKENS = 1000
"""Ends a looping reply; micro replies need a few hundred tokens."""
OUTPUT_RESERVE_USD = (
    MAX_OUTPUT_TOKENS * max(price.output for price in prices.PRICES.values()) / 1e6
)
"""Most that the output of one sample can cost, on the dearest model."""
CACHE_ENV = {"CLAUDE_CODE_PROMPT_CACHE_TTL": "5m"}
"""Cache writes for 5 minutes, not 1 hour: a run is over in minutes, and a 1-hour
write costs 2× input, a 5-minute one 1.25×."""


def sample(
    system: str, prompt: str, model: str | None
) -> tuple[str, float, bool, Tokens]:
    """Run one single-shot ``claude -p`` call; return its text, cost, whether it errored,
    and its tokens.

    An errored call's text is why it failed: stderr, else stdout.
    """
    cmd = [
        "claude", "-p", "--append-system-prompt", system, "--tools", "",
        "--safe-mode", "--no-session-persistence",
        "--exclude-dynamic-system-prompt-sections", "--output-format", "json",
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
            env={
                **os.environ,
                **CACHE_ENV,
                "CLAUDE_CODE_MAX_OUTPUT_TOKENS": str(MAX_OUTPUT_TOKENS),
            },
        )
    try:
        data = json.loads(done.stdout)
    except json.JSONDecodeError:
        return done.stderr or done.stdout, 0.0, True, Tokens()
    cost = float(data.get("total_cost_usd", 0.0))
    event = _event(done.stdout)
    tokens = (_main_tokens(event.model_usage) if event else None) or Tokens()
    if done.returncode or data.get("is_error"):
        return done.stderr or done.stdout, cost, True, tokens
    return str(data.get("result", "")), cost, False, tokens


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

    Runs ``scaffold`` with ``bash -e`` and ``$MICRO_SESSION_ID`` set to ``session_id``,
    the session the agent will run as; accepts the draft it left, then starts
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
    answerer = str(root / "evals" / "answer_proposals.py")
    for cmd in (["bash", "-e", "-c", scaffold], [python, answerer, "--seed"]):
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
        [python, answerer],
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
    """Read stream-json events into what the agent wrote and ran.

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
        for block in event.message.content:
            if event.type == "assistant" and block.type == "text" and block.text:
                steps.append(Step(block.text))
            elif event.type == "assistant" and block.type == "tool_use":
                calls[block.id] = len(steps)
                steps.append(Step(_call(block), block.name))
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


def render(result: Transcript) -> str:
    """Return the trace as markdown: the agent's text, each call and its output."""
    parts: list[str] = []
    if result.error:
        parts.append(f"**Errored:** {result.error}")
    for step in result.steps:
        if not step.tool:
            parts.append(step.text)
            continue
        call = f"$ {step.text}" if step.tool == "Bash" else step.text
        parts.append(f"````\n{call}\n{step.output}".rstrip() + "\n````")
    return "\n\n".join(parts) + "\n"


def mocked_command(
    plugin: pathlib.Path, model: str | None, budget_usd: float, session_id: str
) -> list[str]:
    """Return the ``claude -p`` command of a mocked sample."""
    cmd = [
        "claude", "-p", "--session-id", session_id,
        "--setting-sources", "project", "--strict-mcp-config",
        "--plugin-dir", str(plugin), "--tools", "Bash,Skill,Read",
        "--allowedTools", "Bash(bonsai *)", "Skill", "Read",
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
    """
    assert case.scaffold is not None
    with tempfile.TemporaryDirectory() as tmp:
        plugin = pathlib.Path(tmp) / "plugin"
        project = pathlib.Path(tmp) / "project"
        project.mkdir()
        patch_plugin(root / PLUGIN, plugin, case.guidance, replacement)
        session_id = str(uuid.uuid4())
        try:
            with prepare_project(
                project, case.scaffold, case.answer, root, session_id, timeout
            ):
                return _claude(
                    case.prompt,
                    plugin,
                    project,
                    mocked_command(plugin, model, budget_usd, session_id),
                    timeout,
                    root,
                )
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
        env={**tool_env(root), **CACHE_ENV, "SAIKEI_PLUGIN_DIR": str(plugin)},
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


def default_cost(case: Case) -> float:
    """Return the cost of one sample of ``case`` when no earlier run shows it."""
    if case.scaffold is None:
        return DEFAULT_COST_PER_SAMPLE
    return DEFAULT_MOCKED_COST_PER_SAMPLE


def estimate_usd(
    arm_count: int, runs: int, per_sample: float | None, default: float
) -> float:
    """Return the expected cost of a run."""
    per = default if per_sample is None else per_sample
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
_model_option = click.option("--model", default=None, help="Model for the samples.")


@main.command()
@_case_argument
@_runs_option
@_model_option
def estimate(case: str, runs: int, model: str | None) -> None:
    """Print the expected cost of a run."""
    root = repo_root()
    loaded = _load(case, root)
    count = len(arms(loaded))
    per = latest_cost(root / "evals" / "traces", loaded.name, model)
    total = estimate_usd(count, runs, per, default_cost(loaded))
    source = "default" if per is None else "latest run"
    per_text = default_cost(loaded) if per is None else per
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
@_model_option
@click.option("--jobs", default=4, show_default=True, help="Samples in parallel.")
@click.option(
    "--sample-max-usd",
    default=0.30,
    show_default=True,
    help="Mocked cases: budget of one sample (claude --max-budget-usd).",
)
@click.option(
    "--timeout",
    default=180.0,
    show_default=True,
    help="Mocked cases: seconds before a sample is stopped and counted as errored.",
)
def run(
    case: str,
    runs: int,
    max_cost_usd: float,
    model: str | None,
    jobs: int,
    sample_max_usd: float,
    timeout: float,
) -> None:
    """Sample every arm, print the report, keep the replies."""
    root = repo_root()
    loaded = _load(case, root)
    mocked = loaded.scaffold is not None
    systems = replacements(loaded) if mocked else arms(loaded)
    # Sample number first, so a run stopped by the cap leaves the arms balanced.
    planned = [(arm, n) for n in range(1, runs + 1) for arm in systems]
    samples: list[Sample] = []
    spent = 0.0
    warm: set[str] = set()

    def collect(
        done: collections.abc.Iterable[concurrent.futures.Future[Sample]],
    ) -> None:
        nonlocal spent
        for future in done:
            result = future.result()
            samples.append(result)
            spent += result.cost_usd
            warm.add(result.arm)

    def one(arm: str, n: int) -> Sample:
        if mocked:
            result, stream = mocked_sample(
                loaded, systems[arm], model, sample_max_usd, timeout, root
            )
            errored = bool(result.error)
            matches = find_matches(flag_text(result), loaded.flags)
            text = render(result)
            return Sample(
                arm, n, text, result.cost_usd, errored, matches, stream, result.tokens
            )
        text, cost, errored, tokens = sample(systems[arm], loaded.prompt, model)
        matches = [] if errored else find_matches(text, loaded.flags)
        return Sample(arm, n, text, cost, errored, matches, tokens=tokens)

    def reserve() -> float:
        if mocked:
            return sample_max_usd
        return OUTPUT_RESERVE_USD + max((s.cost_usd for s in samples), default=0.0)

    def fits(running: int) -> bool:
        return spent + (running + 1) * reserve() <= max_cost_usd

    with concurrent.futures.ThreadPoolExecutor(jobs) as pool:
        pending: set[concurrent.futures.Future[Sample]] = set()
        for arm, n in planned:
            while pending and (
                len(pending) >= jobs
                or not fits(len(pending))
                or (n > 1 and arm not in warm)
            ):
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
        if result.stream:
            (folder / f"{result.arm}-{result.n}.jsonl").write_text(
                "".join(result.stream)
            )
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
    click.echo(f"{loaded.name}: {loaded.description}\n")
    click.echo(report(samples, order, len(planned)))
    click.echo(f"\nSpent ${spent:.2f}. Replies: {folder}")


if __name__ == "__main__":
    main()
