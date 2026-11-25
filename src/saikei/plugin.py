"""The bundled Claude Code plugin that teaches agents to use bonsai."""

import collections.abc
import json
import logging
import pathlib
import shutil
import subprocess

from saikei import core, db

_logger = logging.getLogger(__name__)

PLUGIN_DIR = pathlib.Path(__file__).parent / "claude_plugin"

# Both steps are idempotent: re-running re-points the marketplace at this package's folder
# (e.g. after a new virtualenv), and the plugin loads in place from there, so upgrading the
# package upgrades the plugin.
INSTALL_STEPS = [
    ["claude", "plugin", "marketplace", "add", str(PLUGIN_DIR)],
    ["claude", "plugin", "install", "bonsai@saikei"],
]


class InstallError(Exception):
    """A step of installing the plugin into Claude Code failed."""


def _run(argv: list[str]) -> subprocess.CompletedProcess[str]:
    if shutil.which(argv[0]) is None:
        raise InstallError(f"`{argv[0]}` not found on PATH; install Claude Code first")
    return subprocess.run(argv, capture_output=True, text=True, check=False)


def install(
    run: collections.abc.Callable[[list[str]], subprocess.CompletedProcess[str]] = _run,
) -> None:
    """Register the bundled plugin folder as the `saikei` marketplace and install `bonsai`."""
    for argv in INSTALL_STEPS:
        _logger.info("running command=%s", " ".join(argv))
        result = run(argv)
        if result.returncode != 0:
            raise InstallError(
                f"`{' '.join(argv)}` failed with exit code {result.returncode}:\n"
                f"{result.stdout}{result.stderr}".rstrip()
            )


def session_start_output(cwd: pathlib.Path) -> str | None:
    """Return the SessionStart hook JSON, or None outside a project.

    The context is short: the using-bonsai intro, the current focus, the rules on what the
    agent may change and which skill to use, and a pointer to load using-bonsai for the
    rest. A database that cannot be read leaves out the focus; the hook never fails.
    """
    try:
        database = db.find_database(cwd)
    except db.ProjectNotFoundError:
        return None
    skill = (PLUGIN_DIR / "skills" / "using-bonsai" / "SKILL.md").read_text()
    _, _, body = skill.removeprefix("---\n").partition("\n---\n")
    intro, _, _ = body.partition("\n## ")
    parts = [intro.strip()]
    focus_line = _focus_line(database)
    if focus_line is not None:
        parts.append(focus_line)
    parts += [_section(body, heading) for heading in _SESSION_START_SECTIONS]
    parts.append(
        "Load the `bonsai:using-bonsai` skill before running `bonsai` commands: it "
        "explains the tree's concepts and lists the commands."
    )
    return json.dumps(
        {
            "hookSpecificOutput": {
                "hookEventName": "SessionStart",
                "additionalContext": "\n\n".join(parts),
            }
        }
    )


_SESSION_START_SECTIONS = ("## What you may do without asking", "## Which skill when")


def _section(body: str, heading: str) -> str:
    """Return ``heading`` and its text up to the next ``## `` heading.

    Raises
    ------
    ValueError
        If ``body`` has no line ``heading``.
    """
    start = body.find(f"\n{heading}\n")
    if start == -1:
        raise ValueError(f"using-bonsai has no section {heading!r}")
    end = body.find("\n## ", start + 1)
    return body[start : end if end != -1 else None].strip()


def _focus_line(database: pathlib.Path) -> str | None:
    """Return the line naming the current focus, or None if the database cannot be read."""
    try:
        engine = db.open_database(database)
    except Exception:
        _logger.exception("session start could not open the project")
        return None
    try:
        focus = core.focus(engine)
    except Exception:
        _logger.exception("session start could not read the focus")
        return None
    finally:
        engine.dispose()
    if focus is None:
        return "Nothing is in progress: no branch is doing."
    branch_id, title = focus
    return f"Current focus: #{branch_id} {title}"
