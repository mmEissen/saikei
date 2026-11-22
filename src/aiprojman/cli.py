"""Command line entrypoint, used by the agent."""

import logging
import pathlib

import click

from aiprojman import core, db, web

_logger = logging.getLogger(__name__)


@click.group()
def main() -> None:
    """Manage project goals together with an AI agent."""
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s"
    )
    # Alembic narrates every schema check at INFO; only its warnings matter to the user.
    logging.getLogger("alembic").setLevel(logging.WARNING)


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
    try:
        core.open_project(pathlib.Path.cwd()).dispose()
    except db.ProjectNotFoundError as error:
        raise click.ClickException(f"{error} — run `aiprojman init` first") from error
    _logger.info("starting web ui url=http://%s:%d", host, port)
    if not core.is_local_host(host):
        _logger.warning(
            "web ui has no authentication and is reachable from the network host=%s",
            host,
        )
    web.run(host, port)


def _require_title(_ctx: click.Context, _param: click.Parameter, value: str) -> str:
    if not value.strip():
        raise click.BadParameter("must not be empty")
    return value


@main.command()
@click.argument("title", callback=_require_title)
@click.option(
    "--goal", default="", help="What the project as a whole sets out to achieve."
)
def init(title: str, goal: str) -> None:
    """Start a project in the current folder, with TITLE as its root goal."""
    try:
        database = core.init_project(pathlib.Path.cwd(), title, goal)
    except core.ProjectExistsError as error:
        raise click.ClickException(str(error)) from error
    click.echo(f"Created {database}")
