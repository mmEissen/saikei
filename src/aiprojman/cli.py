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
    database = db.find_database(pathlib.Path.cwd())
    _logger.info("starting web ui url=http://%s:%d", host, port)
    if not core.is_local_host(host):
        _logger.warning(
            "web ui has no authentication and is reachable from the network host=%s",
            host,
        )
    web.run(database, host, port)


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
    except core.InvalidTitleError as error:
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
    except core.InvalidTitleError as error:
        raise click.BadParameter(str(error), param_hint="TITLE") from error
    except (core.GoalNotFoundError, core.GoalPrunedError, core.GoalDoneError) as error:
        raise click.ClickException(str(error)) from error
    finally:
        engine.dispose()
    click.echo(goal_id)


@main.command(name="list")
@click.option("--all", "include_done", is_flag=True, help="Also show done goals.")
def list_(include_done: bool) -> None:
    """List goals by priority, highest first (to do and doing; --all adds done).

    RANK is renumbered over the listed goals: 0 is the highest priority, equal numbers are
    tied.
    """
    engine = _open_project()
    try:
        views = core.list_goals(engine, include_done)
    finally:
        engine.dispose()
    click.echo(_format_table(views) if views else "No goals to show.")


@main.command()
@click.argument("goal_id", metavar="ID", type=int)
def show(goal_id: int) -> None:
    """Show goal ID as markdown."""
    engine = _open_project()
    try:
        details = core.get_goal(engine, goal_id)
    except core.GoalNotFoundError as error:
        raise click.ClickException(str(error)) from error
    finally:
        engine.dispose()
    click.echo(_format_goal(details))


def _format_table(views: list[core.GoalView]) -> str:
    header = ("RANK", "ID", "STATUS", "TITLE", "PARENT")
    rows = [
        (
            str(v.rank),
            str(v.id),
            v.status.value,
            v.title,
            "-" if v.parent_id is None else str(v.parent_id),
        )
        for v in views
    ]
    widths = [
        max(len(row[column]) for row in [header, *rows])
        for column in range(len(header))
    ]
    right_aligned = {0, 1, 4}

    def line(cells: tuple[str, ...]) -> str:
        return "  ".join(
            cell.rjust(width) if column in right_aligned else cell.ljust(width)
            for column, (cell, width) in enumerate(zip(cells, widths, strict=True))
        )

    return "\n".join(line(cells) for cells in [header, *rows])


def _format_goal(details: core.GoalDetails) -> str:
    parent = (
        "-"
        if details.parent_id is None
        else f"#{details.parent_id} {details.parent_title}"
    )
    children = ", ".join(f"#{child.id}" for child in details.children) or "-"
    return (
        f"# {details.title} (#{details.id})\n"
        "\n"
        f"Status: {details.status.value}{' (pruned)' if details.pruned else ''}\n"
        f"Parent: {parent}\n"
        f"Children: {children}\n"
        "\n"
        "## Root goal\n"
        "\n"
        f"{details.goal or '(none)'}"
    )


@main.group()
def edit() -> None:
    """Change a goal's title or root goal text."""


@edit.command(name="title")
@click.argument("goal_id", metavar="ID", type=int)
@click.argument("text")
def edit_title(goal_id: int, text: str) -> None:
    """Set the title of goal ID to TEXT."""
    engine = _open_project()
    try:
        core.edit_title(engine, goal_id, text)
    except core.InvalidTitleError as error:
        raise click.BadParameter(str(error), param_hint="TEXT") from error
    except (core.GoalNotFoundError, core.GoalPrunedError) as error:
        raise click.ClickException(str(error)) from error
    finally:
        engine.dispose()


@edit.command(name="goal")
@click.argument("goal_id", metavar="ID", type=int)
@click.argument("text")
def edit_goal(goal_id: int, text: str) -> None:
    """Set the root goal text of goal ID to TEXT (may be empty or span lines)."""
    engine = _open_project()
    try:
        core.edit_goal(engine, goal_id, text)
    except (core.GoalNotFoundError, core.GoalPrunedError) as error:
        raise click.ClickException(str(error)) from error
    finally:
        engine.dispose()
