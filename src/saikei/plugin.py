"""The bundled Claude Code plugin that teaches agents to use bonsai."""

import collections.abc
import json
import logging
import pathlib
import shutil
import subprocess

from saikei import db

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
    """Return the SessionStart hook JSON that loads using-bonsai, or None outside a project.

    Only looks for the database file; never opens it, so starting a session has no side effects.
    """
    try:
        db.find_database(cwd)
    except db.ProjectNotFoundError:
        return None
    skill = (PLUGIN_DIR / "skills" / "using-bonsai" / "SKILL.md").read_text()
    _, _, body = skill.removeprefix("---\n").partition("\n---\n")
    return json.dumps(
        {
            "hookSpecificOutput": {
                "hookEventName": "SessionStart",
                "additionalContext": body.strip(),
            }
        }
    )
