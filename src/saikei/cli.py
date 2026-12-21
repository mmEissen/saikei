"""Command line entrypoint, used by the agent."""

import collections.abc
import json
import logging
import os
import pathlib
import re
import shlex
import signal
import sys
import typing

import click
import sqlalchemy

from saikei import (
    core,
    db,
    models,
    notes,
    ownership,
    plugin,
    proposals,
    upgrade,
    web,
)

_logger = logging.getLogger(__name__)


# Free text such as a markdown list ("- item") may start with "-"; unknown options
# become text instead of an error. A misspelt option still fails as an extra argument.
_FREE_TEXT = {"ignore_unknown_options": True}


@click.group()
@click.option("--agent", "agent_id", hidden=True, default=None)
@click.pass_context
def main(context: click.Context, agent_id: str | None) -> None:
    """Manage a project tree together with an AI agent."""
    context.obj = agent_id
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
    help=f"Port to serve on. [default: {web.DEFAULT_PORT}, or a free port if it is in use]",
)
def ui(host: str, port: int | None) -> None:
    """Start the web UI and print its URL."""
    _open_project().dispose()
    database = db.find_database(pathlib.Path.cwd())
    try:
        server = web.bind(database, host, port)
    except web.PortInUseError as error:
        raise click.ClickException(str(error)) from error
    shown_host = f"[{host}]" if ":" in host else host
    url = f"http://{shown_host}:{server.port}"
    _logger.info("starting web ui url=%s", url)
    if not core.is_local_host(host):
        _logger.warning(
            "web ui has no authentication and is reachable from the network host=%s",
            host,
        )
    click.echo(url)
    server.serve_forever()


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


def _holder() -> tuple[str | None, str | None]:
    """The Claude Code session calling, and the subagent of it (``--agent``, passed by
    the plugin's PreToolUse hook); ``None`` for what is not known."""
    session_id = os.environ.get("CLAUDE_CODE_SESSION_ID") or None
    context = click.get_current_context(silent=True)
    agent_id = None if context is None else context.find_root().obj
    return session_id, agent_id if isinstance(agent_id, str) else None


def _draft(engine: sqlalchemy.Engine, operation: str, **arguments: object) -> bool:
    """Add the change to the draft proposal when it asks first or a draft is open, and
    print what a direct run prints (on stdout) and, on stderr, that it is drafted (for
    the first change, how to send the draft). A change inside the session's owned branch
    applies at once instead and prints what a direct run prints. Returns ``False`` when
    the caller applies it directly.

    Errors of an invalid change come through as the operation raises them.
    """
    try:
        session_id, agent_id = _holder()
        drafted = proposals.draft_if_needed(
            engine, proposals.Step(operation, arguments), session_id, agent_id
        )
    except (proposals.ProposalWaitingError, proposals.DraftBrokenError) as error:
        raise click.ClickException(str(error)) from error
    if drafted is None:
        return False
    if drafted.output:
        click.echo(drafted.output)
    if isinstance(drafted, proposals.Applied):
        return True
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
    click.echo("Accepted")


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
@click.option(
    "--with-children",
    is_flag=True,
    help="Move its open sub-branches along, into rows directly above it.",
)
def move(
    branch_id: int,
    above: int | None,
    below: int | None,
    with_children: bool,
) -> None:
    """Move branch ID to a new row above or below OTHER's row.

    A branch stays above its parent and below the done branches; sub-branches that would end
    up below it move up with it (all of them with --with-children). Prints a note when the
    branch was placed elsewhere. Goes into the draft proposal (see `bonsai commit`).
    """
    given = [
        (placement, target)
        for placement, target in (
            (core.Placement.ABOVE, above),
            (core.Placement.BELOW, below),
        )
        if target is not None
    ]
    if len(given) != 1:
        raise click.UsageError("give exactly one of --above, --below")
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
    "--with-children",
    is_flag=True,
    help="Move its open sub-branches along, into rows directly above it.",
)
def reparent(branch_id: int, parent_id: int, with_children: bool) -> None:
    """Make PARENT the parent of branch ID; it moves directly above its new parent, with
    its open sub-branches directly above it when --with-children is given.

    When a doing branch moves, the doing path changes with it. Done branches are not
    reparented. Goes into the draft proposal (see `bonsai commit`).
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
def status(branch_id: int, status: str) -> None:
    """Set the status of branch ID.

    Doing moves the branch above its todo siblings; other doing branches stay doing. Todo,
    and doing that moves branches or sets branches back to todo, go into the draft
    proposal (see `bonsai commit`); so does every status while a draft is open.
    """
    session_id, agent_id = (
        _holder() if status == models.Status.DOING.value else (None, None)
    )
    claim: dict[str, str] = {} if session_id is None else {"session_id": session_id}
    if session_id is not None and agent_id is not None:
        claim["agent_id"] = agent_id
    engine = _open_project()
    try:
        if not _draft(
            engine, "set_status", branch_id=branch_id, status=status, **claim
        ):
            core.set_status(engine, branch_id, models.Status(status), **claim)
    except (
        core.BranchNotFoundError,
        core.BranchPrunedError,
        core.BranchDoneError,
        core.OpenChildrenError,
        core.BranchClaimedError,
        core.SessionBusyError,
        ownership.PathConflictError,
        ownership.HeldByAgentError,
        ownership.OwnedBranchClaimError,
    ) as error:
        raise click.ClickException(str(error)) from error
    finally:
        engine.dispose()


@main.command()
@click.argument("branch_id", metavar="ID", type=int)
def prune(branch_id: int) -> None:
    """Prune branch ID and its sub-branches from the tree into the compost.

    Branches with done branches below them cannot be pruned; doing branches go back to todo.
    Goes into the draft proposal (see `bonsai commit`).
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

    RANK is renumbered over the listed branches: 0 is the highest priority.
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


def _format_document(label: str, document: core.DocumentView | None) -> str:
    if document is None:
        return ""
    build = "" if document.build is None else f" · {document.build}"
    return f"{label}: {document.path} ({document.state}{build})\n"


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
        + ("Owned: yes\n" if details.owned else "")
        + (f"Owned by #{details.owned_by}\n" if details.owned_by else "")
        + (f"Held by agent {details.held_by}\n" if details.held_by else "")
        + _format_document("Design", details.design)
        + _format_document("Plan", details.plan)
        + f"Worked: {core.format_work(details.worked, details.tokens, details.cost)}\n"
        + (f"Session: {details.session_id}\n" if details.session_id else "")
        + f"Parent: {parent}\n"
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


def _attach(document: models.Document, branch_id: int, path: str) -> None:
    engine = _open_project()
    try:
        root = db.find_database(pathlib.Path.cwd()).parent.parent.resolve()
        file = (pathlib.Path.cwd() / path).resolve()
        if not file.is_relative_to(root) or not file.is_file():
            raise click.ClickException(f"{path} is not a file in the project")
        relative = file.relative_to(root).as_posix()
        if not _draft(
            engine,
            "attach_document",
            branch_id=branch_id,
            document=document.value,
            path=relative,
        ):
            core.attach_document(engine, branch_id, document.value, relative)
    except (
        core.BranchNotFoundError,
        core.BranchPrunedError,
        core.DesignNotApprovedError,
    ) as error:
        raise click.ClickException(str(error)) from error
    finally:
        engine.dispose()


@main.command(name="design")
@click.argument("branch_id", metavar="ID", type=int)
@click.argument("path")
def design(branch_id: int, path: str) -> None:
    """Attach the design doc at PATH to branch ID; it waits for the user's approval in
    the web UI (see `bonsai await-branch`)."""
    _attach(models.Document.DESIGN, branch_id, path)


@main.command(name="plan")
@click.argument("branch_id", metavar="ID", type=int)
@click.argument("path")
def plan(branch_id: int, path: str) -> None:
    """Attach the plan at PATH to branch ID; it waits for the user's approval and build
    mode in the web UI (see `bonsai await-branch`). Needs an approved design if the
    branch has one."""
    _attach(models.Document.PLAN, branch_id, path)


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


@main.command(name="await-branch")
@click.argument("branch_id", metavar="ID", type=int)
def await_branch(branch_id: int) -> None:
    """Wait until the user approves or sends back the design or plan of branch ID, or
    comments on it, and print what the user changed. ID is this session's branch, or a
    branch inside it if it is owned. Blocks without timeout: run it in the background."""
    session_id = os.environ.get("CLAUDE_CODE_SESSION_ID")
    if not session_id:
        raise click.ClickException(
            "bonsai await-branch runs inside a Claude Code session"
        )
    engine = _open_project()
    previous = signal.signal(signal.SIGTERM, _exit_on_sigterm)
    try:
        line = notes.await_note(engine, session_id, branch_id)
    except notes.NotSessionBranchError as error:
        raise click.ClickException(str(error)) from error
    finally:
        signal.signal(signal.SIGTERM, previous)
        engine.dispose()
    click.echo(line)


def _exit_on_sigterm(signum: int, _frame: object) -> None:
    raise SystemExit(128 + signum)


@main.group()
def hook() -> None:
    """Hooks run by the bonsai Claude Code plugin."""


@hook.command(name="session-start")
def hook_session_start() -> None:
    """Print the context that loads the using-bonsai skill, inside a project only; on
    resume, only what the user changed on the session's branch since it was last told."""
    text = sys.stdin.read()
    payload = _payload(text)
    if payload.get("source") == "resume":
        _run_hook(
            lambda engine, session_id, _: _context(
                "SessionStart", notes.note(engine, session_id)
            ),
            text,
        )
        return
    session_id = payload.get("session_id")
    output = plugin.session_start_output(
        pathlib.Path.cwd(), session_id if isinstance(session_id, str) else None
    )
    if output is not None:
        click.echo(output)


@hook.command(name="prompt-submit")
def hook_prompt_submit() -> None:
    """Start timing the agent's turn on its session's branch, and tell the agent what the user
    changed on its branch (UserPromptSubmit hook)."""

    def record(
        engine: sqlalchemy.Engine, session_id: str, _: dict[str, object]
    ) -> str | None:
        core.start_turn(engine, session_id)
        return _context("UserPromptSubmit", notes.note(engine, session_id))

    _run_hook(record)


def _context(event: str, line: str | None) -> str | None:
    """The hook JSON that adds ``line`` to the agent's context; ``None`` without a line."""
    if line is None:
        return None
    return json.dumps(
        {"hookSpecificOutput": {"hookEventName": event, "additionalContext": line}}
    )


def _payload(text: str) -> dict[str, object]:
    """The hook input as an object; empty when it is not a JSON object."""
    try:
        loaded: object = json.loads(text or "null")
    except ValueError:
        return {}
    return typing.cast("dict[str, object]", loaded) if isinstance(loaded, dict) else {}


@hook.command(name="stop")
def hook_stop() -> None:
    """Stop timing the agent's turn and record its tokens (Stop hook)."""
    _run_hook(
        lambda engine, session_id, payload: core.end_turn(
            engine, session_id, _path(payload, "transcript_path")
        )
    )


@hook.command(name="tool-done")
def hook_tool_done() -> None:
    """Tell the agent what the user changed on its branch during its turn (synchronous
    PostToolUse hook)."""
    _run_hook(
        lambda engine, session_id, _: _context(
            "PostToolUse", notes.note(engine, session_id)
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


@hook.command(name="pre-tool")
def hook_pre_tool() -> None:
    """Tell bonsai which subagent calls it: add ``--agent=ID`` to each ``bonsai`` command
    a subagent runs (PreToolUse hook on Bash)."""

    def rewrite(
        _engine: sqlalchemy.Engine, _session_id: str, payload: dict[str, object]
    ) -> str | None:
        agent_id = payload.get("agent_id")
        tool_input = payload.get("tool_input")
        if (
            not isinstance(agent_id, str)
            or payload.get("tool_name") != "Bash"
            or not isinstance(tool_input, dict)
        ):
            return None
        command = typing.cast("dict[str, object]", tool_input).get("command")
        if not isinstance(command, str):
            return None
        rewritten = _BONSAI_COMMAND.sub(
            lambda found: f"{found[1]}bonsai --agent={shlex.quote(agent_id)}", command
        )
        if rewritten == command:
            return None
        return json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "updatedInput": {**tool_input, "command": rewritten},
                }
            }
        )

    _run_hook(rewrite)


_BONSAI_COMMAND = re.compile(r"((?:^|&&|\|\||;|\|)\s*)bonsai(?=\s|$)")


@hook.command(name="subagent-stop")
def hook_subagent_stop() -> None:
    """Record a finished subagent's tokens on the branch it was spawned for, and end its
    hold on a sub-tree of an owned branch (SubagentStop hook)."""

    def record(
        engine: sqlalchemy.Engine, session_id: str, payload: dict[str, object]
    ) -> None:
        agent_id = payload.get("agent_id")
        transcript_path = _path(payload, "agent_transcript_path")
        if isinstance(agent_id, str) and transcript_path is not None:
            core.record_agent(engine, session_id, agent_id, transcript_path)
        if isinstance(agent_id, str):
            core.end_agent(engine, session_id, agent_id)

    _run_hook(record)


def _path(payload: dict[str, object], key: str) -> pathlib.Path | None:
    value = payload.get(key)
    return pathlib.Path(value) if isinstance(value, str) else None


def _run_hook(
    record: collections.abc.Callable[
        [sqlalchemy.Engine, str, dict[str, object]], str | None
    ],
    text: str | None = None,
) -> None:
    """Run ``record`` with the project, session id and hook input (``text``, else read
    from stdin); print what it returns.

    Never fails: a hook error must not get in the way of the user's prompt.
    """
    try:
        payload = _payload(sys.stdin.read() if text is None else text)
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
        output = record(engine, session_id, payload)
    except Exception:
        _logger.exception("hook could not record the turn")
        return
    finally:
        engine.dispose()
    if output is not None:
        click.echo(output)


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
