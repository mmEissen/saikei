"""Shared actions. The CLI and the web UI both call these; neither holds logic of its own."""

import aiprojman


def version() -> str:
    """Return the installed aiprojman version."""
    return aiprojman.__version__
