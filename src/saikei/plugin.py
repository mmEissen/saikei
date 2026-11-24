"""The bundled Claude Code plugin that teaches agents to use bonsai."""

import json
import pathlib

from saikei import db

PLUGIN_DIR = pathlib.Path(__file__).parent / "claude_plugin"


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
