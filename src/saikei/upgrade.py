"""Upgrade the system install of saikei, the uv tool, and re-point the Claude plugin."""

import collections.abc
import logging
import pathlib
import shutil
import subprocess

_logger = logging.getLogger(__name__)


class UpgradeError(Exception):
    """A step of upgrading saikei failed."""


def _run(argv: list[str]) -> subprocess.CompletedProcess[str]:
    if shutil.which(argv[0]) is None:
        raise UpgradeError(f"`{argv[0]}` not found on PATH; install uv first")
    return subprocess.run(argv, capture_output=True, text=True, check=False)


def upgrade(
    run: collections.abc.Callable[[list[str]], subprocess.CompletedProcess[str]] = _run,
) -> None:
    """Upgrade the `saikei` uv tool to the latest release and re-point the Claude plugin.

    The plugin is re-pointed by the system `bonsai`, not this process, so running this from a
    development venv still points the plugin at the system install.
    """

    def step(argv: list[str]) -> str:
        _logger.info("running command=%s", " ".join(argv))
        result = run(argv)
        if result.returncode != 0:
            raise UpgradeError(
                f"`{' '.join(argv)}` failed with exit code {result.returncode}:\n"
                f"{result.stdout}{result.stderr}".rstrip()
            )
        return result.stdout

    step(["uv", "tool", "upgrade", "saikei"])
    bin_dir = pathlib.Path(step(["uv", "tool", "dir", "--bin"]).strip())
    step([str(bin_dir / "bonsai"), "plugin", "install"])
