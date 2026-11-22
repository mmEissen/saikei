"""Shared actions. The CLI and the web UI both call these; neither holds logic of its own."""

import aiprojman


def version() -> str:
    """Return the installed aiprojman version."""
    return aiprojman.__version__


_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def is_local_host(host: str) -> bool:
    """Return whether serving on ``host`` keeps the web UI reachable only from this machine."""
    return host in _LOCAL_HOSTS
