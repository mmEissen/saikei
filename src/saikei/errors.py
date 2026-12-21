"""Errors shared by the modules below the CLI and the web UI."""


class RefusedError(Exception):
    """The user's or agent's request is refused; nothing is changed. The message says why."""
