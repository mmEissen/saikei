"""Command line entrypoint, used by the agent."""

import collections.abc
import json
import logging
import pathlib
import signal
import sys
import typing

import click
import sqlalchemy

from saikei import core, db, history, models, plugin, proposals, upgrade, web

_logger = logging.getLogger(__name__)


# Free text such as a markdown list ("- item") may start with "-"; unknown options
# become text instead of an error. A misspelt option still fails as an extra argument.
_FREE_TEXT = {"ignore_unknown_options": True}


@click.group()
def main() -> None:
    """Manage a project tree together with an AI agent."""
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s"
    )
    # Alembic narrates every schema check at INFO; only its warnings matter to the user.
    logging.getLogger("alembic").setLevel(logging.WARNING)


@main.command()
def version() -> None:
    """Print the saikei version."""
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
        raise click.ClickException(f"{error} — run `bonsai init` first") from error


DRAFT_HINT = (
    "Added to a draft proposal; nothing is applied yet. Add more changes, then send it "
    "to the user with bonsai commit (it waits for the answer: run it in the "
    "background), or drop it with bonsai discard."
)


def _draft(engine: sqlalchemy.Engine, operation: str, **arguments: object) -> bool:
    """Add the change to the draft proposal when it asks first or a draft is open, and
    print what a direct run prints (on stdout) and, on stderr, that it is drafted (for
    the first change, how to send the draft). Returns ``False`` when the caller applies it directly.

    Errors of an invalid change come through as the operation raises them.
    """
    try:
        drafted = proposals.draft_if_needed(
            engine, proposals.Step(operation, arguments)
        )
    except (proposals.ProposalWaitingError, proposals.DraftBrokenError) as error:
        raise click.ClickException(str(error)) from error
    if drafted is None:
        return False
    if drafted.output:
        click.echo(drafted.output)
    if drafted.opened:
        click.echo(DRAFT_HINT, err=True)
    else:
        # A forgotten draft must not swallow a change silently.
        click.echo(
            f"Added to draft proposal #{drafted.proposal_id} ({drafted.changes} changes);"
            " nothing is applied yet.",
            err=True,
        )
    return True


@main.command(name="commit")
def commit_() -> None:
    """Send the draft proposal to the user and wait for the answer in the web UI.

    Blocks without timeout: run it in the background. Exits 1 when the user rejects it
    (printing the reason) or the tree changed before the user accepted it.
    """
    engine = _open_project()
    try:
        try:
            proposal_id = proposals.commit(engine)
        except (
            proposals.NoDraftError,
            proposals.ProposalWaitingError,
            proposals.DraftBrokenError,
        ) as error:
            raise click.ClickException(str(error)) from error
        # Claude Code stops background tasks with SIGTERM; exiting through SystemExit
        # runs await_proposal's cleanup, which withdraws the proposal.
        previous = signal.signal(signal.SIGTERM, _exit_on_sigterm)
        try:
            proposal = proposals.await_proposal(engine, proposal_id)
        finally:
            signal.signal(signal.SIGTERM, previous)
    finally:
        engine.dispose()
    if proposal.status is models.ProposalStatus.REJECTED:
        raise click.ClickException(
            f"Rejected: {proposal.reason}" if proposal.reason else "Rejected"
        )
    if proposal.status is not models.ProposalStatus.ACCEPTED:
        raise click.ClickException("Not applied: the tree changed")


@main.command()
def discard() -> None:
    """Drop the draft proposal."""
    engine = _open_project()
    try:
        count = proposals.discard(engine)
    except proposals.NoDraftError as error:
        raise click.ClickException(str(error)) from error
    finally:
        engine.dispose()
    click.echo(f"Discarded the draft ({count} change{'' if count == 1 else 's'}).")


@main.command(context_settings=_FREE_TEXT)
@click.argument("title")
@click.option(
    "--goal", default="", help="What the project as a whole sets out to achieve."
)
def init(title: str, goal: str) -> None:
    """Start a project in the current folder, with TITLE as its trunk."""
    try:
        database = core.init_project(pathlib.Path.cwd(), title, goal)
    except core.InvalidTitleError as error:
        raise click.BadParameter(str(error), param_hint="TITLE") from error
    except core.ProjectExistsError as error:
        raise click.ClickException(str(error)) from error
    click.echo(f"Created {database}")


@main.command(context_settings=_FREE_TEXT)
@click.argument("parent_id", type=int)
@click.argument("title")
@click.option("--goal", default="", help="What this branch sets out to achieve.")
def branch(parent_id: int, title: str, goal: str) -> None:
    """Create a sub-branch of PARENT_ID titled TITLE and print its id.

    The new branch is to do and ranks directly above its parent. Joins the draft proposal
    (see `bonsai commit`).
    """
    engine = _open_project()
    try:
        _draft(engine, "create_branch", parent_id=parent_id, title=title, goal=goal)
    except core.InvalidTitleError as error:
        raise click.BadParameter(str(error), param_hint="TITLE") from error
    except (
        core.BranchNotFoundError,
        core.BranchPrunedError,
        core.BranchDoneError,
    ) as error:
        raise click.ClickException(str(error)) from error
    finally:
        engine.dispose()


@main.command()
@click.argument("branch_id", metavar="ID", type=int)
@click.option("--above", type=int, metavar="OTHER", help="New row above OTHER's row.")
@click.option("--below", type=int, metavar="OTHER", help="New row below OTHER's row.")
@click.option("--tie", type=int, metavar="OTHER", help="Into OTHER's row.")
@click.option(
    "--with-children",
    is_flag=True,
    help="Move its open sub-branches along, into rows directly above it.",
)
def move(
    branch_id: int,
    above: int | None,
    below: int | None,
    tie: int | None,
    with_children: bool,
) -> None:
    """Move branch ID to a new row above or below OTHER's row, or into OTHER's row (--tie).

    A branch stays above its parent and below the done branches; sub-branches that would end
    up below it move up with it (all of them with --with-children). Prints a note when the
    branch was placed elsewhere. Goes into the draft proposal (see `bonsai commit`).
    """
    given = [
        (placement, target)
        for placement, target in (
            (core.Placement.ABOVE, above),
            (core.Placement.BELOW, below),
            (core.Placement.TIE, tie),
        )
        if target is not None
    ]
    if len(given) != 1:
        raise click.UsageError("give exactly one of --above, --below, --tie")
    [(placement, target_id)] = given
    engine = _open_project()
    try:
        _draft(
            engine,
            "move_branch",
            branch_id=branch_id,
            placement=placement.value,
            target_id=target_id,
            with_descendants=with_children,
        )
    except (
        core.BranchNotFoundError,
        core.BranchPrunedError,
        core.BranchDoneError,
        core.TrunkMoveError,
        core.SameBranchMoveError,
    ) as error:
        raise click.ClickException(str(error)) from error
    finally:
        engine.dispose()


@main.command()
@click.argument("branch_id", metavar="ID", type=int)
@click.argument("parent_id", metavar="PARENT", type=int)
@click.option(
    "--confirm", metavar="TOKEN", help="Apply a reparent shown by an earlier run."
)
@click.option(
    "--with-children",
    is_flag=True,
    help="Move its open sub-branches along, into rows directly above it.",
)
def reparent(
    branch_id: int, parent_id: int, confirm: str | None, with_children: bool
) -> None:
    """Make PARENT the parent of branch ID; it moves directly above its new parent, with
    its open sub-branches directly above it when --with-children is given.

    When a doing branch moves, the doing path changes with it. Done branches are not
    reparented. Goes into the draft proposal (see `bonsai commit`). --confirm is
    ignored.
    """
    engine = _open_project()
    try:
        _draft(
            engine,
            "reparent_branch",
            branch_id=branch_id,
            parent_id=parent_id,
            with_descendants=with_children,
        )
    except (
        core.BranchNotFoundError,
        core.BranchPrunedError,
        core.BranchDoneError,
        core.TrunkMoveError,
        core.ReparentCycleError,
    ) as error:
        raise click.ClickException(str(error)) from error
    finally:
        engine.dispose()


@main.command()
@click.argument("branch_id", metavar="ID", type=int)
@click.argument("status", type=click.Choice([status.value for status in models.Status]))
@click.option(
    "--confirm", metavar="TOKEN", help="Apply a change shown by an earlier run."
)
def status(branch_id: int, status: str, confirm: str | None) -> None:
    """Set the status of branch ID.

    Doing moves the branch to the top priority and makes it the only focus; when that moves
    it or sets other branches back to todo, nothing changes and the change is printed with a
    token: run again with --confirm TOKEN to apply exactly that change. Todo goes into the
    draft proposal (see `bonsai commit`), and so does every status while a draft is open.
    """
    engine = _open_project()
    try:
        if not _draft(engine, "set_status", branch_id=branch_id, status=status):
            core.set_status(engine, branch_id, models.Status(status), confirmed=confirm)
    except core.ConfirmationNeededError as error:
        raise click.ClickException(
            f"{error.change.summary}. Run again with --confirm {error.change.token}"
        ) from error
    except (
        core.BranchNotFoundError,
        core.BranchPrunedError,
        core.BranchDoneError,
        core.OpenChildrenError,
    ) as error:
        raise click.ClickException(str(error)) from error
    finally:
        engine.dispose()


@main.command()
@click.argument("branch_id", metavar="ID", type=int)
@click.option(
    "--confirm", metavar="TOKEN", help="Apply a prune shown by an earlier run."
)
def prune(branch_id: int, confirm: str | None) -> None:
    """Prune branch ID and its sub-branches from the tree into the compost.

    Branches with done branches below them cannot be pruned; doing branches go back to todo.
    Goes into the draft proposal (see `bonsai commit`). --confirm is ignored.
    `bonsai restore` takes it back.
    """
    engine = _open_project()
    try:
        _draft(engine, "prune_branch", branch_id=branch_id)
    except (
        core.BranchNotFoundError,
        core.BranchPrunedError,
        core.TrunkPruneError,
        core.DonePruneError,
    ) as error:
        raise click.ClickException(str(error)) from error
    finally:
        engine.dispose()


@main.command()
@click.option(
    "--confirm", metavar="TOKEN", help="Apply an undo shown by an earlier run."
)
def undo(confirm: str | None) -> None:
    """Undo the newest change to the tree, whoever made it.

    Taking back a change the user made in the web UI changes nothing on the first run: it
    prints the change and a token. Run again with --confirm TOKEN to undo exactly that.
    """
    _step(core.undo, confirm)


@main.command()
@click.option(
    "--confirm", metavar="TOKEN", help="Apply a redo shown by an earlier run."
)
def redo(confirm: str | None) -> None:
    """Redo the oldest undone change.

    Redoing a change the user made in the web UI needs --confirm TOKEN, like undo.
    """
    _step(core.redo, confirm)


def _step(
    run: collections.abc.Callable[..., history.Step], confirm: str | None
) -> None:
    engine = _open_project()
    try:
        step = run(engine, confirmed=confirm)
    except history.StepConfirmationNeededError as error:
        raise click.ClickException(
            f"{error}. Run again with --confirm {error.step.token}"
        ) from error
    except (
        history.NothingToUndoError,
        history.NothingToRedoError,
        history.StepRefusedError,
    ) as error:
        raise click.ClickException(str(error)) from error
    finally:
        engine.dispose()
    click.echo(step.summary)


@main.command()
def compost() -> None:
    """List the compost: pruned branches, newest prune first, sub-branches indented."""
    engine = _open_project()
    try:
        entries = core.compost(engine)
    finally:
        engine.dispose()
    if not entries:
        click.echo("Compost is empty.")
        return
    lines: list[tuple[str, str]] = []

    def add(node: core.CompostNode, depth: int) -> None:
        lines.append((str(node.branch.id), "  " * depth + node.branch.title))
        for child in node.children:
            add(child, depth + 1)

    for entry in entries:
        add(entry, 0)
    width = max(len("ID"), *(len(branch_id) for branch_id, _ in lines))
    click.echo(f"{'ID':>{width}}  TITLE")
    for branch_id, title in lines:
        click.echo(f"{branch_id:>{width}}  {title}")


@main.command()
@click.argument("branch_id", metavar="ID", type=int)
@click.argument("parent_id", metavar="PARENT", type=int)
def restore(branch_id: int, parent_id: int) -> None:
    """Take branch ID out of the compost and put it under PARENT, with its sub-branches.

    ID may be a compost entry or a branch inside one. It moves directly above PARENT, its
    sub-branches directly above it. Statuses stay to-do.
    Goes into the draft proposal (see `bonsai commit`).
    """
    engine = _open_project()
    try:
        _draft(engine, "restore_branch", branch_id=branch_id, parent_id=parent_id)
    except (
        core.BranchNotFoundError,
        core.NotInCompostError,
        core.BranchPrunedError,
        core.BranchDoneError,
    ) as error:
        raise click.ClickException(str(error)) from error
    finally:
        engine.dispose()


@main.command(name="list")
@click.option("--all", "include_done", is_flag=True, help="Also show done branches.")
def list_(include_done: bool) -> None:
    """List branches by priority, highest first (to do and doing; --all adds done).

    RANK is renumbered over the listed branches: 0 is the highest priority, equal numbers are
    tied.
    """
    engine = _open_project()
    try:
        views = core.list_branches(engine, include_done)
    finally:
        engine.dispose()
    click.echo(_format_table(views) if views else "No branches to show.")


@main.command()
@click.argument("branch_id", metavar="ID", type=int)
def show(branch_id: int) -> None:
    """Show branch ID as markdown."""
    engine = _open_project()
    try:
        details = core.get_branch(engine, branch_id)
    except core.BranchNotFoundError as error:
        raise click.ClickException(str(error)) from error
    finally:
        engine.dispose()
    click.echo(_format_branch(details))


def _format_table(views: list[core.BranchView]) -> str:
    header = ("RANK", "ID", "STATUS", "EST", "TITLE", "PARENT")
    rows = [
        (
            str(v.rank),
            str(v.id),
            v.status.value,
            "-" if v.estimate is None else v.estimate.label,
            v.title,
            "-" if v.parent_id is None else str(v.parent_id),
        )
        for v in views
    ]
    widths = [
        max(len(row[column]) for row in [header, *rows])
        for column in range(len(header))
    ]
    right_aligned = {0, 1, 5}

    def line(cells: tuple[str, ...]) -> str:
        return "  ".join(
            cell.rjust(width) if column in right_aligned else cell.ljust(width)
            for column, (cell, width) in enumerate(zip(cells, widths, strict=True))
        )

    return "\n".join(line(cells) for cells in [header, *rows])


def _format_branch(details: core.BranchDetails) -> str:
    parent = (
        "-"
        if details.parent is None
        else f"#{details.parent.id} {details.parent.title}"
    )
    children = ", ".join(f"#{child.id}" for child in details.children) or "-"
    return (
        f"# {details.title} (#{details.id})\n"
        "\n"
        f"Status: {details.status.value}{' (pruned)' if details.pruned else ''}\n"
        f"Estimate: {_format_estimate(details.estimate)}\n"
        f"Worked: {core.format_work(details.worked, details.tokens, details.cost)}\n"
        f"Parent: {parent}\n"
        f"Children: {children}\n"
        "\n"
        "## Goal\n"
        "\n"
        f"{details.goal or '(none)'}"
        + (f"\n\n## Details\n\n{details.details}" if details.details else "")
        + (
            f"\n\n## Threads\n\n{_format_threads(details.threads)}"
            if details.threads
            else ""
        )
    )


def _format_estimate(estimate: models.Size | None) -> str:
    return "-" if estimate is None else f"{estimate.label} ({estimate.time})"


def _format_threads(threads: tuple[core.ThreadView, ...]) -> str:
    return "\n\n".join(
        f"### Thread #{thread.id}\n\n"
        + "\n\n".join(
            f"**{comment.author.value}** ({core.local_time(comment.created_at):%Y-%m-%d %H:%M}): {comment.text}"
            for comment in thread.comments
        )
        for thread in threads
    )


@main.group()
def edit() -> None:
    """Change a branch's title, goal, details text or estimate."""


@edit.command(name="title", context_settings=_FREE_TEXT)
@click.argument("branch_id", metavar="ID", type=int)
@click.argument("text")
def edit_title(branch_id: int, text: str) -> None:
    """Set the title of branch ID to TEXT. Goes into the draft proposal (see `bonsai commit`)."""
    engine = _open_project()
    try:
        _draft(engine, "edit_title", branch_id=branch_id, title=text)
    except core.InvalidTitleError as error:
        raise click.BadParameter(str(error), param_hint="TEXT") from error
    except (core.BranchNotFoundError, core.BranchPrunedError) as error:
        raise click.ClickException(str(error)) from error
    finally:
        engine.dispose()


@edit.command(name="goal", context_settings=_FREE_TEXT)
@click.argument("branch_id", metavar="ID", type=int)
@click.argument("text")
def edit_goal(branch_id: int, text: str) -> None:
    """Set the goal text of branch ID to TEXT (may be empty or span lines).

    Goes into the draft proposal (see `bonsai commit`).
    """
    engine = _open_project()
    try:
        _draft(engine, "edit_goal", branch_id=branch_id, goal=text)
    except (core.BranchNotFoundError, core.BranchPrunedError) as error:
        raise click.ClickException(str(error)) from error
    finally:
        engine.dispose()


@edit.command(name="details", context_settings=_FREE_TEXT)
@click.argument("branch_id", metavar="ID", type=int)
@click.argument("text")
@click.option(
    "--append",
    is_flag=True,
    help="Add TEXT after the existing details, separated by a blank line.",
)
def edit_details(branch_id: int, text: str, append: bool) -> None:
    """Set the details of branch ID to TEXT (markdown; may be empty or span lines).

    Replacing goes into the draft proposal (see `bonsai commit`); --append applies at
    once unless a draft is open.
    """
    engine = _open_project()
    try:
        if not _draft(
            engine, "edit_details", branch_id=branch_id, details=text, append=append
        ):
            core.edit_details(engine, branch_id, text, append=True)
    except (core.BranchNotFoundError, core.BranchPrunedError) as error:
        raise click.ClickException(str(error)) from error
    finally:
        engine.dispose()


@edit.command(name="estimate")
@click.argument("branch_id", metavar="ID", type=int)
@click.argument(
    "size",
    metavar="SIZE",
    type=click.Choice(
        [*(size.label for size in models.Size), "-"], case_sensitive=False
    ),
)
def edit_estimate(branch_id: int, size: str) -> None:
    """Set the estimate of branch ID to SIZE (XS, S, M, L, XL), or clear it with -.

    Sizes are engineer time: XS << 1 hour, S ~ 1 hour, M ~ 1 day, L ~ 1 week,
    XL >> 1 week.
    """
    estimate = None if size == "-" else models.Size(size.lower())
    engine = _open_project()
    try:
        if not _draft(
            engine,
            "edit_estimate",
            branch_id=branch_id,
            size=None if estimate is None else estimate.value,
        ):
            core.edit_estimate(engine, branch_id, estimate)
    except (core.BranchNotFoundError, core.BranchPrunedError) as error:
        raise click.ClickException(str(error)) from error
    finally:
        engine.dispose()


@main.command(context_settings=_FREE_TEXT)
@click.argument("branch_id", metavar="ID", type=int)
@click.argument("text")
def comment(branch_id: int, text: str) -> None:
    """Start a thread on branch ID with comment TEXT (markdown); prints the thread id."""
    engine = _open_project()
    try:
        thread_id = core.start_thread(engine, branch_id, text)
    except (
        core.EmptyCommentError,
        core.BranchNotFoundError,
        core.BranchPrunedError,
    ) as error:
        raise click.ClickException(str(error)) from error
    finally:
        engine.dispose()
    click.echo(thread_id)


@main.command(context_settings=_FREE_TEXT)
@click.argument("thread_id", metavar="THREAD", type=int)
@click.argument("text")
def reply(thread_id: int, text: str) -> None:
    """Add comment TEXT (markdown) to thread THREAD."""
    engine = _open_project()
    try:
        core.reply(engine, thread_id, text)
    except (
        core.EmptyCommentError,
        core.ThreadNotFoundError,
        core.BranchPrunedError,
    ) as error:
        raise click.ClickException(str(error)) from error
    finally:
        engine.dispose()


@main.command(name="await")
@click.argument("thread_id", metavar="THREAD", type=int)
def await_(thread_id: int) -> None:
    """Wait until the user replies on THREAD and print the reply. Blocks without timeout: run it in the background."""
    engine = _open_project()
    # Claude Code stops background tasks with SIGTERM; exiting through SystemExit runs
    # await_reply's cleanup, which hides the waiting dot.
    previous = signal.signal(signal.SIGTERM, _exit_on_sigterm)
    try:
        replies = core.await_reply(engine, thread_id)
    except (core.ThreadNotFoundError, core.BranchPrunedError) as error:
        raise click.ClickException(str(error)) from error
    finally:
        signal.signal(signal.SIGTERM, previous)
        engine.dispose()
    click.echo("\n\n".join(comment.text for comment in replies))


def _exit_on_sigterm(signum: int, _frame: object) -> None:
    raise SystemExit(128 + signum)


@main.group()
def hook() -> None:
    """Hooks run by the bonsai Claude Code plugin."""


@hook.command(name="session-start")
def hook_session_start() -> None:
    """Print the context that loads the using-bonsai skill, inside a project only."""
    output = plugin.session_start_output(pathlib.Path.cwd())
    if output is not None:
        click.echo(output)


@hook.command(name="prompt-submit")
def hook_prompt_submit() -> None:
    """Start timing the agent's turn on the focus branch (UserPromptSubmit hook)."""
    _run_hook(lambda engine, session_id, _: core.start_turn(engine, session_id))


@hook.command(name="stop")
def hook_stop() -> None:
    """Stop timing the agent's turn and record its tokens (Stop hook)."""
    _run_hook(
        lambda engine, session_id, payload: core.end_turn(
            engine, session_id, _path(payload, "transcript_path")
        )
    )


@hook.command(name="progress")
def hook_progress() -> None:
    """Record the running turn's tokens so far (PostToolUse hook)."""

    def record(
        engine: sqlalchemy.Engine, session_id: str, payload: dict[str, object]
    ) -> None:
        transcript_path = _path(payload, "transcript_path")
        if transcript_path is not None:
            core.progress(engine, session_id, transcript_path)

    _run_hook(record)


@hook.command(name="subagent-stop")
def hook_subagent_stop() -> None:
    """Record a finished subagent's tokens on the branch it was spawned for
    (SubagentStop hook)."""

    def record(
        engine: sqlalchemy.Engine, session_id: str, payload: dict[str, object]
    ) -> None:
        agent_id = payload.get("agent_id")
        transcript_path = _path(payload, "agent_transcript_path")
        if isinstance(agent_id, str) and transcript_path is not None:
            core.record_agent(engine, session_id, agent_id, transcript_path)

    _run_hook(record)


def _path(payload: dict[str, object], key: str) -> pathlib.Path | None:
    value = payload.get(key)
    return pathlib.Path(value) if isinstance(value, str) else None


def _run_hook(
    record: collections.abc.Callable[[sqlalchemy.Engine, str, dict[str, object]], None],
) -> None:
    """Run ``record`` with the project, session id and hook input read from stdin.

    Silent and never fails: a hook error must not get in the way of the user's prompt.
    """
    try:
        loaded: object = json.loads(sys.stdin.read() or "null")
        if not isinstance(loaded, dict):
            return
        payload = typing.cast("dict[str, object]", loaded)
        session_id = payload.get("session_id")
        if not isinstance(session_id, str):
            return
        cwd = payload.get("cwd")
        folder = pathlib.Path(cwd) if isinstance(cwd, str) else pathlib.Path.cwd()
        engine = core.open_project(folder)
    except ValueError, db.ProjectNotFoundError:
        return
    except Exception:
        _logger.exception("hook could not open the project")
        return
    try:
        record(engine, session_id, payload)
    except Exception:
        _logger.exception("hook could not record the turn")
    finally:
        engine.dispose()


@main.group(name="plugin")
def plugin_() -> None:
    """The bonsai Claude Code plugin."""


@plugin_.command(name="install")
def plugin_install() -> None:
    """Install or re-point the bonsai plugin in Claude Code, for the current user."""
    try:
        plugin.install()
    except plugin.InstallError as error:
        raise click.ClickException(str(error)) from error
    click.echo("Installed bonsai plugin. Restart Claude Code to load it.")


@main.command(name="upgrade")
def upgrade_() -> None:
    """Upgrade the system install of saikei and re-point the Claude plugin."""
    try:
        upgrade.upgrade()
    except upgrade.UpgradeError as error:
        raise click.ClickException(str(error)) from error
    click.echo("Upgraded saikei. Restart Claude Code to load the new plugin.")
