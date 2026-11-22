"""Command line entrypoint, used by the agent."""

import logging
import pathlib

import click
import sqlalchemy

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
    _open_project().dispose()
    _logger.info("starting web ui url=http://%s:%d", host, port)
    if not core.is_local_host(host):
        _logger.warning(
            "web ui has no authentication and is reachable from the network host=%s",
            host,
        )
    web.run(host, port)


def _open_project() -> sqlalchemy.Engine:
    try:
        return core.open_project(pathlib.Path.cwd())
    except db.ProjectNotFoundError as error:
        raise click.ClickException(f"{error} — run `aiprojman init` first") from error


@main.command()
@click.argument("title")
@click.option(
    "--goal", default="", help="What the project as a whole sets out to achieve."
)
def init(title: str, goal: str) -> None:
    """Start a project in the current folder, with TITLE as its root goal."""
    try:
        database = core.init_project(pathlib.Path.cwd(), title, goal)
    except core.EmptyTitleError as error:
        raise click.BadParameter(str(error), param_hint="TITLE") from error
    except core.ProjectExistsError as error:
        raise click.ClickException(str(error)) from error
    click.echo(f"Created {database}")


@main.command()
@click.argument("parent_id", type=int)
@click.argument("title")
@click.option("--goal", default="", help="What this sub-goal sets out to achieve.")
def branch(parent_id: int, title: str, goal: str) -> None:
    """Create a sub-goal of PARENT_ID titled TITLE and print its id.

    The new goal is to do and ranks directly above its parent.
    """
    engine = _open_project()
    try:
        goal_id = core.create_goal(engine, parent_id, title, goal)
    except core.EmptyTitleError as error:
        raise click.BadParameter(str(error), param_hint="TITLE") from error
    except (core.GoalNotFoundError, core.GoalPrunedError, core.GoalDoneError) as error:
        raise click.ClickException(str(error)) from error
    finally:
        engine.dispose()
    click.echo(goal_id)
