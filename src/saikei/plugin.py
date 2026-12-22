"""The bundled Claude Code plugin that teaches agents to use bonsai."""

import collections.abc
import json
import logging
import os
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


def session_start_output(cwd: pathlib.Path, session_id: str | None) -> str | None:
    """Return the SessionStart hook JSON, or None outside a project.

    The context is short: an intro, the branch ``session_id`` works on if it holds one, the
    rules on what the agent may change and which skill to use, and a pointer to load
    using-bonsai for the rest. A database that cannot be read leaves out the branch; the
    hook never fails. ``$SAIKEI_PLUGIN_DIR``, when set, is the plugin folder the template is
    read from (micro-tests point it at a patched copy).
    """
    try:
        database = db.find_database(cwd)
    except db.ProjectNotFoundError:
        return None
    plugin_dir = pathlib.Path(os.environ.get("SAIKEI_PLUGIN_DIR") or PLUGIN_DIR)
    template = (plugin_dir / "hooks" / "session-start.md").read_text()
    branch_line = None if session_id is None else _branch_line(database, session_id)
    if branch_line is None:
        context = template.replace("{focus}\n\n", "")
    else:
        context = template.replace("{focus}", branch_line)
    return json.dumps(
        {
            "hookSpecificOutput": {
                "hookEventName": "SessionStart",
                "additionalContext": context.strip(),
            }
        }
    )


def _branch_line(database: pathlib.Path, session_id: str) -> str | None:
    """Return the line naming the branch ``session_id`` works on, or None if it holds none
    or the database cannot be read."""
    try:
        engine = db.open_database(database)
    except Exception:
        _logger.exception("session start could not open the project")
        return None
    try:
        branch = core.session_branch(engine, session_id)
    except Exception:
        _logger.exception("session start could not read the session's branch")
        return None
    finally:
        engine.dispose()
    if branch is None:
        return None
    branch_id, title = branch
    return f"You work on #{branch_id} {title}"
