"""Command line entrypoint, used by the agent."""

import logging

import click

from aiprojman import core, web

_logger = logging.getLogger(__name__)


@click.group()
def main() -> None:
    """Manage project goals together with an AI agent."""
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s"
    )


@main.command()
def version() -> None:
    """Print the aiprojman version."""
    click.echo(core.version())


@main.command()
@click.option(
    "--host", default="127.0.0.1", show_default=True, help="Interface to serve on."
)
@click.option(
    "--port",
    type=click.IntRange(1, 65535),
    default=8765,
    show_default=True,
    help="Port to serve on.",
)
def ui(host: str, port: int) -> None:
    """Start the web UI."""
    _logger.info("starting web ui url=http://%s:%d", host, port)
    if not core.is_local_host(host):
        _logger.warning(
            "web ui has no authentication and is reachable from the network host=%s",
            host,
        )
    web.run(host, port)
