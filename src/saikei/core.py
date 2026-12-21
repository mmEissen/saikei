"""Shared actions. The CLI and the web UI both call these; neither holds logic of its own."""

import collections.abc
import dataclasses
import datetime
import enum
import hashlib
import importlib.metadata
import json
import os
import pathlib
import unicodedata

import sqlalchemy
import sqlalchemy.orm

import saikei
from saikei import db, history, layout, models, notes, ownership, spans


def version() -> str:
    """Return the installed saikei version."""
    return saikei.__version__


def is_dev_install() -> bool:
    """Return whether saikei runs from an editable install of a checkout (``uv sync``), not
    from a release."""
    direct_url = importlib.metadata.distribution("saikei").read_text("direct_url.json")
    if direct_url is None:
        return False
    dir_info: dict[str, object] = json.loads(direct_url).get("dir_info", {})
    return dir_info.get("editable") is True


_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def is_local_host(host: str) -> bool:
    """Return whether serving on ``host`` keeps the web UI reachable only from this machine."""
    return host in _LOCAL_HOSTS


class InvalidTitleError(ValueError):
    """A branch title breaks the title rules."""


class EmptyTitleError(InvalidTitleError):
    """A branch title is empty or only whitespace."""

    def __init__(self) -> None:
        super().__init__("title must not be empty")


def _require_title(title: str) -> None:
    if not title.strip():
        raise EmptyTitleError
    # Titles are one line in every list and heading; a line break or tab would split or
    # misalign them. Control characters (category Cc) cover both, and terminal escapes.
    if any(unicodedata.category(character) == "Cc" for character in title):
        raise InvalidTitleError(
            "title must be a single line without tabs or control characters"
        )


class ProjectExistsError(Exception):
    """The folder already holds a project."""

    def __init__(self, folder: pathlib.Path) -> None:
        super().__init__(f"a bonsai project already exists in {folder}")


def init_project(folder: pathlib.Path, title: str, goal: str = "") -> pathlib.Path:
    """Start a project in ``folder``: create its database and trunk.

    The ``.bonsai`` folder gets a ``.gitignore`` so the database stays out of git.

    Returns
    -------
    pathlib.Path
        The new database file.

    Raises
    ------
    ProjectExistsError
        If ``folder`` already holds a project; nothing is changed.
    """
    _require_title(title)
    database = folder / db.DATABASE_PATH
    if database.exists():
        raise ProjectExistsError(folder)
    database.parent.mkdir(exist_ok=True)
    (database.parent / ".gitignore").write_text("*\n")
    # Build the database under a temporary name and move it into place only when complete:
    # a failed or interrupted init leaves no half-made project behind, and os.link refuses
    # to overwrite, so parallel inits cannot both succeed.
    building = database.with_name(f"{database.name}.init-{os.getpid()}")
    try:
        engine = db.open_database(building)
        try:
            with sqlalchemy.orm.Session(engine) as session:
                session.add(models.Branch(title=title, goal=goal, rank=0))
                session.commit()
            with engine.connect() as connection:
                # Fold the WAL into the main file so the file alone holds everything.
                connection.exec_driver_sql("PRAGMA journal_mode=DELETE")
        finally:
            engine.dispose()
        try:
            os.link(building, database)
        except FileExistsError as error:
            raise ProjectExistsError(folder) from error
    finally:
        for leftover in (
            building,
            *(building.with_name(building.name + s) for s in ("-wal", "-shm")),
        ):
            leftover.unlink(missing_ok=True)
    return database


def open_project(folder: pathlib.Path) -> sqlalchemy.Engine:
    """Open the nearest project at or above ``folder``, upgrading its database if needed.

    Raises
    ------
    db.ProjectNotFoundError
        If there is no project at or above ``folder``.
    """
    return db.open_database(db.find_database(folder))


class BranchNotFoundError(Exception):
    def __init__(self, branch_id: int) -> None:
        super().__init__(f"branch {branch_id} does not exist")


class BranchPrunedError(Exception):
    def __init__(self, branch_id: int) -> None:
        super().__init__(f"branch {branch_id} is pruned")


class ThreadNotFoundError(Exception):
    def __init__(self, thread_id: int) -> None:
        super().__init__(f"thread {thread_id} does not exist")


class DesignNotApprovedError(Exception):
    def __init__(self, branch_id: int) -> None:
        super().__init__(
            f"the design of #{branch_id} is not approved yet: attach the plan after the"
            " user approves the design"
        )


class DocumentNotWaitingError(Exception):
    def __init__(self, branch_id: int, document: models.Document) -> None:
        super().__init__(f"the {document} of #{branch_id} is not waiting for approval")


class DocumentChangedError(Exception):
    def __init__(self, branch_id: int, document: models.Document) -> None:
        super().__init__(
            f"the {document} of #{branch_id} changed since you opened it: look again"
        )


class BuildModeError(ValueError):
    def __init__(self, document: models.Document) -> None:
        super().__init__(
            "approving a plan needs a build mode"
            if document == models.Document.PLAN
            else f"a {document} has no build mode"
        )


class EmptyCommentError(ValueError):
    def __init__(self) -> None:
        super().__init__("comment is empty")


class BranchDoneError(Exception):
    def __init__(
        self, branch_id: int, reason: str = "a done branch cannot get new sub-branches"
    ) -> None:
        super().__init__(f"branch {branch_id} is done; {reason}")


class DoneBranchMoveError(BranchDoneError):
    """Done branches never move and are never a move's target: their order is history."""

    def __init__(self, branch_id: int) -> None:
        super().__init__(branch_id, "done branches keep their place")


class TrunkMoveError(Exception):
    def __init__(self) -> None:
        super().__init__("the trunk cannot be moved")


class ReparentCycleError(ValueError):
    def __init__(self, branch_id: int, parent_id: int) -> None:
        super().__init__(
            f"branch {parent_id} is {branch_id} or under it; "
            "a branch cannot move under itself"
        )


class TrunkPruneError(Exception):
    def __init__(self) -> None:
        super().__init__("the trunk cannot be pruned")


class DonePruneError(Exception):
    def __init__(self, done_ids: list[int]) -> None:
        listed = ", ".join(f"#{branch_id}" for branch_id in done_ids)
        super().__init__(f"done branches cannot be pruned ({listed})")


class NotInCompostError(Exception):
    def __init__(self, branch_id: int) -> None:
        super().__init__(f"branch {branch_id} is not in the compost")


class SameBranchMoveError(ValueError):
    def __init__(self) -> None:
        super().__init__("a branch cannot be moved relative to itself")


def create_branch(
    engine: sqlalchemy.Engine, parent_id: int, title: str, goal: str = ""
) -> int:
    """Branch a new to-do sub-branch off ``parent_id`` and return its id.

    The new branch ranks directly above its parent: every branch ranked higher than the parent
    moves up one step, keeping their order, and the new branch takes the freed step.

    Raises
    ------
    EmptyTitleError, BranchNotFoundError, BranchPrunedError, BranchDoneError
        Nothing is changed.
    """
    _require_title(title)
    with db.write_session(engine, f"add “{title}” under #{parent_id}") as session:
        parent = _editable_branch(session, parent_id)
        if parent.status is models.Status.DONE:
            raise BranchDoneError(parent_id)
        for above in session.scalars(
            sqlalchemy.select(models.Branch).where(models.Branch.rank < parent.rank)
        ):
            above.rank -= 1
        child = models.Branch(
            parent_id=parent_id, title=title, goal=goal, rank=parent.rank - 1
        )
        session.add(child)
        session.commit()
        return child.id


class Placement(enum.StrEnum):
    ABOVE = "above"
    """A new row directly above the target's row."""
    BELOW = "below"
    """A new row directly below the target's row."""


@dataclasses.dataclass(frozen=True)
class MoveResult:
    message: str | None
    """None when placed as asked; otherwise why the branch ended up elsewhere."""


def move_branch(
    engine: sqlalchemy.Engine,
    branch_id: int,
    placement: Placement,
    target_id: int,
    *,
    with_descendants: bool = False,
) -> MoveResult:
    """Move one branch relative to ``target_id``'s row; see ``move_branches``."""
    return move_branches(
        engine, [branch_id], placement, target_id, with_descendants=with_descendants
    )


def move_branches(
    engine: sqlalchemy.Engine,
    branch_ids: collections.abc.Sequence[int],
    placement: Placement,
    target_id: int,
    *,
    with_descendants: bool = False,
) -> MoveResult:
    """Move branches as one block relative to ``target_id``'s row, in one undo step.

    The block is the branches' rows in their current order (a row shared by several of them
    stays shared); a branch on the path between two of them joins it. Only visible branches (see ``tree_nodes``) take part; a row is a distinct
    rank among them. Clamps keep the tree valid: the block goes no lower than directly
    above the highest row holding the parent of a moved branch that is not moved itself, and
    no higher than directly below the lowest done row. Between them, the priority rule
    holds: a moved to-do branch goes no higher than directly below its lowest doing sibling,
    a moved doing branch no lower than directly above its highest to-do sibling (that one
    wins). Descendants that end up at or below
    the block are lifted into new rows directly above it, keeping their order; every other
    branch keeps its row. With ``with_descendants``, all their open descendants move into
    rows directly above it instead (see ``_place``). Visible branches are renumbered
    (rank = row index), others keep their rank.

    Raises
    ------
    BranchNotFoundError, SameBranchMoveError, BranchPrunedError, TrunkMoveError,
    DoneBranchMoveError
        Nothing is changed. Not visible counts as pruned. ``SameBranchMoveError`` when
        ``target_id`` is one of the moved branches.
    """
    moved = sorted(set(branch_ids))
    with db.write_session(engine, f"move {_listed(moved)}") as session:
        branches: list[models.Branch] = []
        for branch_id in moved:
            branch = session.get(models.Branch, branch_id)
            if branch is None:
                raise BranchNotFoundError(branch_id)
            branches.append(branch)
        target = session.get(models.Branch, target_id)
        if target is None:
            raise BranchNotFoundError(target_id)
        if target_id in moved:
            raise SameBranchMoveError
        rows = _rows(session)
        visible = {b.id for row in rows for b in row}
        for checked in (*branches, target):
            if checked.id not in visible:
                raise BranchPrunedError(checked.id)
        for branch in branches:
            if branch.parent_id is None:
                raise TrunkMoveError
        for checked in (*branches, target):
            if checked.status is models.Status.DONE:
                raise DoneBranchMoveError(checked.id)

        by_id = {b.id: b for row in rows for b in row}
        in_block = set(moved)
        for branch in branches:
            between: list[int] = []
            ancestor = branch.parent_id
            while ancestor is not None and ancestor not in moved:
                between.append(ancestor)
                ancestor = by_id[ancestor].parent_id
            if ancestor is not None:
                in_block.update(between)
        block = [
            row for row in ([b for b in r if b.id in in_block] for r in rows) if row
        ]
        rows = [
            row for row in ([b for b in r if b.id not in in_block] for r in rows) if row
        ]
        row_index = {b.id: index for index, row in enumerate(rows) for b in row}
        parent_row, parent_id = min(
            (row_index[b.parent_id], b.parent_id)
            for b in (by_id[branch_id] for branch_id in in_block)
            if b.parent_id is not None and b.parent_id not in in_block
        )
        lowest_done_row = max(
            (
                index
                for index, row in enumerate(rows)
                if any(b.status is models.Status.DONE for b in row)
            ),
            default=-1,
        )
        target_row = row_index[target_id]
        position = target_row + 1 if placement is Placement.BELOW else target_row
        message: str | None = None
        if position <= lowest_done_row:
            position = lowest_done_row + 1
            message = "placed directly below the done branches"
        outside = [
            by_id[b]
            for b in in_block
            if by_id[b].parent_id is not None and by_id[b].parent_id not in in_block
        ]
        lowest_doing = max(
            (
                (row_index[s.id], s.id)
                for b in outside
                if b.status is models.Status.TODO
                for s in _siblings(rows, b)
                if s.status is models.Status.DOING
            ),
            default=None,
        )
        highest_todo = min(
            (
                (row_index[s.id], s.id)
                for b in outside
                if b.status is models.Status.DOING
                for s in _siblings(rows, b)
                if s.status is models.Status.TODO
            ),
            default=None,
        )
        if lowest_doing is not None and position <= lowest_doing[0]:
            position = lowest_doing[0] + 1
            message = f"placed directly below doing sibling #{lowest_doing[1]}"
        if highest_todo is not None and position > highest_todo[0]:
            position = highest_todo[0]
            message = f"placed directly above todo sibling #{highest_todo[1]}"
        if position > parent_row:
            position = parent_row
            message = f"placed directly above parent #{parent_id}"
        rows = _place(rows, block, position, with_descendants=with_descendants)
        if _keep_sibling_rule(rows, [by_id[b] for b in in_block]):
            message = "placed to keep doing branches above todo siblings"
        session.commit()
        return MoveResult(message)


def _listed(ids: collections.abc.Iterable[int]) -> str:
    return ", ".join(f"#{branch_id}" for branch_id in ids)


def _place(
    rows: list[list[models.Branch]],
    block: list[list[models.Branch]],
    row: int,
    *,
    with_descendants: bool = False,
) -> list[list[models.Branch]]:
    """Put the rows of ``block`` before index ``row``, then lift the block's descendants at
    or below it into new rows directly above it (keeping their order) and renumber every row
    (rank = row index). ``rows`` must not hold the block's branches. Returns the new rows.

    With ``with_descendants``, every open descendant is lifted, wherever it is, so the block
    and its sub-branches form one block; rows left empty are dropped. Done branches never move.
    """
    rows[row:row] = block

    members = {b.id for current in block for b in current}
    descendants = {
        descendant
        for member in members
        for descendant in _descendant_ids(member, rows)
        if descendant not in members
    }
    lifted: list[list[models.Branch]] = []
    for current in rows[0 if with_descendants else row :]:
        moving = [
            b
            for b in current
            if b.id in descendants and b.status is not models.Status.DONE
        ]
        if moving:
            lifted.append(moving)
            current[:] = [b for b in current if b not in moving]
    placed = (
        [current for current in rows[:row] if current]
        + lifted
        + [current for current in rows[row:] if current]
    )

    for index, current in enumerate(placed):
        for b in current:
            b.rank = index
    return placed


class OpenChildrenError(Exception):
    def __init__(self, branch_id: int, child_ids: list[int]) -> None:
        listed = ", ".join(f"#{child_id}" for child_id in child_ids)
        super().__init__(f"branch {branch_id} has open sub-branches {listed}")


class BranchClaimedError(Exception):
    def __init__(self, branch_id: int, session_id: str) -> None:
        super().__init__(
            f"#{branch_id} belongs to session {session_id}: "
            f"resume it with claude --resume {session_id}"
        )


class SessionBusyError(Exception):
    def __init__(self, branch_id: int) -> None:
        super().__init__(
            f"this session works on #{branch_id}: start a new session for another branch"
        )


@dataclasses.dataclass(frozen=True)
class StatusChange:
    """What ``set_status`` does (or would do) to the tree."""

    branch_id: int
    status: models.Status
    moved: tuple[int, ...]
    """Branches whose row changes, ascending ids."""
    promoted: tuple[int, ...]
    """Ancestors going from to-do to doing, ascending ids."""
    demoted: tuple[int, ...]
    """Branches going from doing to to-do, ascending ids."""

    @property
    def needs_confirm(self) -> bool:
        return self.status is models.Status.DOING and bool(self.moved or self.demoted)

    @property
    def token(self) -> str:
        """Short fingerprint: equal changes have equal tokens."""
        fields = (
            self.branch_id,
            self.status.value,
            self.moved,
            self.promoted,
            self.demoted,
        )
        return hashlib.sha256(repr(fields).encode()).hexdigest()[:8]

    @property
    def summary(self) -> str:
        parts: list[str] = []
        if self.moved:
            several = len(self.moved) > 1
            verb = "move" if several else "moves"
            if self.status is models.Status.DONE:
                where = " below the done branches"
            elif self.status is models.Status.DOING:
                where = f" above {'their' if several else 'its'} todo siblings"
            else:
                where = ""
            parts.append(f"{_listed(self.moved)} {verb}{where}")
        if self.promoted:
            parts.append(f"{_listed(self.promoted)} now doing")
        if self.demoted:
            parts.append(f"{_listed(self.demoted)} back to todo")
        return "; ".join(parts)


class ConfirmationNeededError(Exception):
    """The change has side effects the caller has not confirmed; nothing was changed."""

    def __init__(self, change: StatusChange) -> None:
        super().__init__(change.summary)
        self.change = change


def set_status(
    engine: sqlalchemy.Engine,
    branch_id: int,
    status: models.Status,
    *,
    confirmed: str | None = None,
    session_id: str | None = None,
    agent_id: str | None = None,
) -> StatusChange:
    """Set a branch's status, keeping the priority rules true, and return what changed.

    Priority rule: every doing branch ranks above its to-do siblings.

    - Doing: its to-do ancestors become doing; no other branch changes status. The branch
      and each promoted ancestor ranked below a to-do sibling move directly above the
      highest one (see ``_place``).
    - Done: needs every visible child done; the branch gets its own row directly below the
      done rows.
    - Reopening (done to to-do/doing): needs the parent open; the branch moves to the top
      open row.
    - Doing to to-do: its doing descendants become to-do too.
    - A branch becoming to-do ranked above a doing sibling moves directly below the lowest
      one.

    The trunk never moves. Only visible branches (see ``tree_nodes``) take part. The same
    status as now changes nothing.

    Doing with ``session_id`` claims the branch for that Claude Code session (not its
    ancestors), also when it is doing already. A branch keeps the session that claimed it;
    a session claims one branch. Inside the session's owned branch it claims nothing: the
    branch becomes the session's current branch (``ownership.take_path``); an ancestor
    of the current branch changes nothing. With ``agent_id``, a subagent of the session
    takes the sub-tree of the branch (``ownership.take_path``) and then works inside it
    the same way.

    Raises
    ------
    ConfirmationNeededError
        The change ``needs_confirm`` and ``confirmed`` is not its ``token``.
    BranchNotFoundError, BranchPrunedError, OpenChildrenError, BranchDoneError
        Nothing is changed. Not visible counts as pruned.
    BranchClaimedError, SessionBusyError
        Nothing is changed: the branch belongs to another session (also through an owned
        ancestor), or ``session_id`` has claimed another branch.
    ownership.PathConflictError
        Nothing is changed: the branch is in the session's owned branch, off its doing
        path.
    ownership.HeldByAgentError
        Nothing is changed: another subagent holds the branch.
    """
    done, doing, todo = models.Status.DONE, models.Status.DOING, models.Status.TODO
    with db.write_session(engine, f"status #{branch_id} → {status.value}") as session:
        branch = session.get(models.Branch, branch_id)
        if branch is None:
            raise BranchNotFoundError(branch_id)
        rows = _rows(session)
        own_row = next((index for index, row in enumerate(rows) if branch in row), None)
        if own_row is None:
            raise BranchPrunedError(branch_id)
        claim = session_id if status is doing else None
        path_taken = False
        if claim is not None:
            held = ownership.held_by(session, branch_id)
            if held is not None and held != (claim, agent_id):
                raise ownership.HeldByAgentError(branch_id, held[1])
        if claim is not None and (
            branch_id in ownership.scope(session, claim, agent_id)
            or (agent_id is not None and branch_id in ownership.scope(session, claim))
        ):
            if not ownership.take_path(session, claim, branch_id, agent_id):
                return StatusChange(branch_id, status, (), (), ())
            claim = None
            path_taken = True
        if claim is not None:
            _check_claim(session, branch, claim)
        if branch.status is status:
            if claim is not None and branch.session_id is None:
                branch.session_id = claim
                notes.start_cursor(session, claim)
                session.flush()
                spans.claim(session, claim, branch_id)
                session.commit()
            elif path_taken:
                session.commit()
            return StatusChange(branch_id, status, (), (), ())
        visible = {b.id: b for row in rows for b in row}
        if status is done:
            open_children = sorted(
                b.id
                for b in visible.values()
                if b.parent_id == branch_id and b.status is not done
            )
            if open_children:
                raise OpenChildrenError(branch_id, open_children)
        elif (
            branch.status is done
            and branch.parent_id is not None
            and visible[branch.parent_id].status is done
        ):
            raise BranchDoneError(
                branch.parent_id, "its sub-branches cannot be reopened"
            )

        descendants = _descendant_ids(branch_id, rows)
        ancestors: list[int] = []
        parent_id = branch.parent_id
        while parent_id is not None:
            ancestors.append(parent_id)
            parent_id = visible[parent_id].parent_id

        above = [b for row in rows[:own_row] for b in row]
        row_mates = [b for b in rows[own_row] if b is not branch]
        reopens = branch.status is done
        if branch.parent_id is None:
            to_top = False
        elif status is done:
            to_top = bool(row_mates) or any(b.status is not done for b in above)
        elif reopens:
            below = [b for row in rows[own_row + 1 :] for b in row]
            to_top = not (
                all(b.status is done or b.id in descendants for b in above)
                and not any(b.status is done for b in row_mates + below)
            )
        else:
            to_top = False

        promoted: list[int] = []
        demoted: list[int] = []
        lifted: list[models.Branch] = []
        lowered = False
        if status is doing:
            promoted = [a for a in ancestors if visible[a].status is todo]
            lifted = [
                b
                for b in [*(visible[a] for a in reversed(promoted)), branch]
                if b.parent_id is not None
                and (b is not branch or not reopens)
                and _todo_sibling_above(rows, b) is not None
            ]
        elif status is todo:
            if branch.status is doing:
                demoted = [d for d in descendants if visible[d].status is doing]
            lowered = branch.parent_id is not None and (
                _doing_sibling_below(rows, branch) is not None
                or (
                    reopens
                    and any(
                        b.parent_id == branch.parent_id and b.status is doing
                        for b in visible.values()
                    )
                )
            )
        moved = {b.id for b in lifted}
        if to_top or lowered:
            moved.add(branch_id)
        change = StatusChange(
            branch_id,
            status,
            tuple(sorted(moved)),
            tuple(sorted(promoted)),
            tuple(sorted(demoted)),
        )
        if change.needs_confirm and confirmed != change.token:
            raise ConfirmationNeededError(change)

        branch.status = status
        if claim is not None and branch.session_id is None:
            branch.session_id = claim
            notes.start_cursor(session, claim)
            session.flush()
            spans.claim(session, claim, branch_id)
        for promoted_id in change.promoted:
            visible[promoted_id].status = doing
        for demoted_id in change.demoted:
            visible[demoted_id].status = todo
        if to_top:
            others = _without(rows, branch)
            lowest_done_row = max(
                (
                    index
                    for index, row in enumerate(others)
                    if any(b.status is done for b in row)
                ),
                default=-1,
            )
            rows = _place(others, [[branch]], lowest_done_row + 1)
        for current in lifted:
            sibling = _todo_sibling_above(rows, current)
            if sibling is not None:
                rows = _put(rows, current, sibling, below=False)
        if status is todo:
            sibling = _doing_sibling_below(rows, branch)
            if sibling is not None:
                rows = _put(rows, branch, sibling, below=True)
        session.commit()
        return change


def _todo_sibling_above(
    rows: list[list[models.Branch]], branch: models.Branch
) -> models.Branch | None:
    """The highest to-do sibling of ``branch`` in its row or above, if any."""
    for row in rows:
        for b in row:
            if (
                b is not branch
                and b.parent_id == branch.parent_id
                and b.status is models.Status.TODO
            ):
                return b
        if branch in row:
            return None
    return None


def _doing_sibling_below(
    rows: list[list[models.Branch]], branch: models.Branch
) -> models.Branch | None:
    """The lowest doing sibling of ``branch`` in its row or below, if any."""
    for row in reversed(rows):
        for b in row:
            if (
                b is not branch
                and b.parent_id == branch.parent_id
                and b.status is models.Status.DOING
            ):
                return b
        if branch in row:
            return None
    return None


def _keep_sibling_rule(
    rows: list[list[models.Branch]], moved: list[models.Branch]
) -> bool:
    """Put each doing branch among ``moved`` and their siblings directly above its highest
    to-do sibling, and each to-do one directly below its lowest doing sibling, until the
    priority rule holds for them. Return whether anything moved."""
    parents = {b.parent_id for b in moved if b.parent_id is not None}
    changed = False
    while True:
        for row in list(rows):
            for b in row:
                if b.parent_id not in parents:
                    continue
                if b.status is models.Status.DOING:
                    anchor = _todo_sibling_above(rows, b)
                    below = False
                elif b.status is models.Status.TODO:
                    anchor = _doing_sibling_below(rows, b)
                    below = True
                else:
                    continue
                if anchor is not None:
                    rows[:] = _put(rows, b, anchor, below=below)
                    changed = True
                    break
            else:
                continue
            break
        else:
            return changed


def _siblings(
    rows: list[list[models.Branch]], branch: models.Branch
) -> list[models.Branch]:
    return [
        b
        for row in rows
        for b in row
        if b is not branch and b.parent_id == branch.parent_id
    ]


def _without(
    rows: list[list[models.Branch]], branch: models.Branch
) -> list[list[models.Branch]]:
    return [row for row in ([b for b in r if b is not branch] for r in rows) if row]


def _put(
    rows: list[list[models.Branch]],
    branch: models.Branch,
    anchor: models.Branch,
    *,
    below: bool,
) -> list[list[models.Branch]]:
    """Give ``branch`` its own row directly above (or below) ``anchor``'s row; see
    ``_place``."""
    others = _without(rows, branch)
    index = next(i for i, row in enumerate(others) if anchor in row)
    return _place(others, [[branch]], index + below)


def link_session(engine: sqlalchemy.Engine, branch_id: int, session_id: str) -> str:
    """Link a branch to a Claude Code session, whatever its status; return the branch's
    session id.

    A branch that has a session keeps it: nothing is written and its session id is
    returned. The link is one undo step.

    Raises
    ------
    BranchNotFoundError, BranchPrunedError
        Nothing is changed.
    """
    with db.write_session(engine, f"start session for #{branch_id}") as session:
        branch = _editable_branch(session, branch_id)
        if branch.session_id is not None:
            return branch.session_id
        branch.session_id = session_id
        notes.start_cursor(session, session_id)
        session.commit()
        return session_id


def _check_claim(
    session: sqlalchemy.orm.Session, branch: models.Branch, session_id: str
) -> None:
    owner = ownership.owner_session(session, branch.id)
    if owner is not None and owner != session_id:
        raise BranchClaimedError(branch.id, owner)
    held = session.scalar(
        sqlalchemy.select(models.Branch.id).where(
            models.Branch.session_id == session_id, models.Branch.id != branch.id
        )
    )
    if held is not None:
        raise SessionBusyError(held)


@dataclasses.dataclass(frozen=True)
class Prune:
    """What ``prune_branch`` does (or would do) to the tree."""

    branch_id: int
    descendants: tuple[int, ...]
    """Visible branches below it, pruned along with it, ascending ids."""
    demoted: tuple[int, ...] = ()
    """Pruned branches going from doing to to-do, ascending ids."""

    @property
    def token(self) -> str:
        """Short fingerprint: equal prunes have equal tokens."""
        fields = (self.branch_id, self.descendants, self.demoted)
        return hashlib.sha256(repr(fields).encode()).hexdigest()[:8]

    @property
    def summary(self) -> str:
        def listed(ids: tuple[int, ...]) -> str:
            return ", ".join(f"#{branch_id}" for branch_id in ids)

        summary = f"prunes #{self.branch_id}"
        if self.descendants:
            summary += f" and sub-branches {listed(self.descendants)}"
        if self.demoted:
            summary += f"; {listed(self.demoted)} back to todo"
        return summary


class PruneConfirmationNeededError(Exception):
    """Pruning is not confirmed with the prune's token; nothing was changed."""

    def __init__(self, prune: Prune) -> None:
        super().__init__(prune.summary)
        self.prune = prune


def prune_branch(
    engine: sqlalchemy.Engine, branch_id: int, *, confirmed: str | None = None
) -> Prune:
    """Prune a branch: it and everything below it leave the tree for the compost.

    Only the branch itself is marked; its descendants are hidden by the pruned ancestor (see
    ``tree_nodes``). The compost holds only to-do branches: a subtree with a done branch is
    refused, doing branches in it become to-do. Ranks stay as they are. Every prune needs
    ``confirmed`` to be its ``token``, which covers the sub-branches and their statuses, so
    a token goes stale when the subtree changes.

    Raises
    ------
    PruneConfirmationNeededError
        ``confirmed`` is not the prune's ``token``.
    BranchNotFoundError, BranchPrunedError, TrunkPruneError, DonePruneError
        Nothing is changed. Not visible counts as pruned.
    """
    with db.write_session(engine, f"prune #{branch_id}") as session:
        branch = session.get(models.Branch, branch_id)
        if branch is None:
            raise BranchNotFoundError(branch_id)
        rows = _rows(session)
        if not any(branch in row for row in rows):
            raise BranchPrunedError(branch_id)
        if branch.parent_id is None:
            raise TrunkPruneError()
        descendants = _descendant_ids(branch_id, rows)
        subtree = [b for row in rows for b in row if b.id in descendants or b is branch]
        done = sorted(b.id for b in subtree if b.status is models.Status.DONE)
        if done:
            raise DonePruneError(done)
        demoted = sorted(b.id for b in subtree if b.status is models.Status.DOING)
        prune = Prune(branch_id, tuple(sorted(descendants)), tuple(demoted))
        if confirmed != prune.token:
            raise PruneConfirmationNeededError(prune)
        for b in subtree:
            b.status = models.Status.TODO
        branch.pruned_at = datetime.datetime.now(datetime.UTC).replace(tzinfo=None)
        session.commit()
        return prune


@dataclasses.dataclass(frozen=True)
class Reparent:
    """What ``reparent_branches`` does (or would do) to the tree."""

    branch_ids: tuple[int, ...]
    """The branches asked to move, ascending ids."""
    parent_id: int
    promoted: tuple[int, ...]
    """New ancestors going from to-do to doing, ascending ids."""
    demoted: tuple[int, ...]
    """Old ancestors going from doing to to-do, ascending ids."""

    @property
    def needs_confirm(self) -> bool:
        return bool(self.promoted or self.demoted)

    @property
    def token(self) -> str:
        """Short fingerprint: equal reparents have equal tokens."""
        fields = (self.branch_ids, self.parent_id, self.promoted, self.demoted)
        return hashlib.sha256(repr(fields).encode()).hexdigest()[:8]

    @property
    def summary(self) -> str:
        parts = [f"{_listed(self.branch_ids)} now under #{self.parent_id}"]
        if self.promoted:
            parts.append(f"{_listed(self.promoted)} now doing")
        if self.demoted:
            parts.append(f"{_listed(self.demoted)} back to todo")
        return "; ".join(parts)


class ReparentConfirmationNeededError(Exception):
    """The reparent changes statuses and is not confirmed; nothing was changed."""

    def __init__(self, reparent: Reparent) -> None:
        super().__init__(reparent.summary)
        self.reparent = reparent


def reparent_branch(
    engine: sqlalchemy.Engine,
    branch_id: int,
    parent_id: int,
    *,
    confirmed: str | None = None,
    with_descendants: bool = False,
) -> Reparent:
    """Make ``parent_id`` the parent of ``branch_id``; see ``reparent_branches``."""
    return reparent_branches(
        engine,
        [branch_id],
        parent_id,
        confirmed=confirmed,
        with_descendants=with_descendants,
    )


def reparent_branches(
    engine: sqlalchemy.Engine,
    branch_ids: collections.abc.Sequence[int],
    parent_id: int,
    *,
    confirmed: str | None = None,
    with_descendants: bool = False,
) -> Reparent:
    """Make ``parent_id`` the parent of each branch in ``branch_ids``, in one undo step.

    A branch whose ancestor is also given keeps its parent and moves along with that
    ancestor. Each moved branch gets a new row directly above its new parent's row, the
    top one first so they keep their order, its descendants lifted above it (all open ones
    with ``with_descendants``; see ``_place``). When a moved branch is doing, its old
    ancestors off the new path to the trunk left without a doing child become to-do and its
    to-do new ancestors become doing; that needs ``confirmed`` to be the reparent's
    ``token``. The priority rule then holds: a moved doing branch and each promoted
    ancestor go directly above their highest to-do sibling, each demoted ancestor directly
    below its lowest doing sibling. A branch already under
    ``parent_id`` changes nothing. Only visible branches (see ``tree_nodes``) take part;
    done branches are never reparented.

    Raises
    ------
    ReparentConfirmationNeededError
        The reparent ``needs_confirm`` and ``confirmed`` is not its ``token``.
    BranchNotFoundError, BranchPrunedError, TrunkMoveError, ReparentCycleError,
    DoneBranchMoveError, BranchDoneError
        Nothing is changed. Not visible counts as pruned.
    """
    done, doing, todo = models.Status.DONE, models.Status.DOING, models.Status.TODO
    asked = sorted(set(branch_ids))
    label = f"reparent {_listed(asked)} → #{parent_id}"
    with db.write_session(engine, label) as session:
        branches: list[models.Branch] = []
        for branch_id in asked:
            branch = session.get(models.Branch, branch_id)
            if branch is None:
                raise BranchNotFoundError(branch_id)
            branches.append(branch)
        parent = session.get(models.Branch, parent_id)
        if parent is None:
            raise BranchNotFoundError(parent_id)
        rows = _rows(session)
        visible = {b.id: b for row in rows for b in row}
        for checked in (*branches, parent):
            if checked.id not in visible:
                raise BranchPrunedError(checked.id)
        for branch in branches:
            if branch.parent_id is None:
                raise TrunkMoveError
            if parent_id == branch.id or parent_id in _descendant_ids(branch.id, rows):
                raise ReparentCycleError(branch.id, parent_id)
            if branch.status is done:
                raise DoneBranchMoveError(branch.id)
        if parent.status is done:
            raise BranchDoneError(parent_id)

        def path(start: int | None) -> list[int]:
            ids: list[int] = []
            while start is not None:
                ids.append(start)
                start = visible[start].parent_id
            return ids

        row_index = {b.id: index for index, row in enumerate(rows) for b in row}
        moving = sorted(
            (
                b
                for b in branches
                if b.parent_id != parent_id
                and not set(path(b.parent_id)).intersection(asked)
            ),
            key=lambda b: row_index[b.id],
        )
        promoted: set[int] = set()
        demoted: set[int] = set()
        new_path = path(parent_id)
        moving_ids = {b.id for b in moving}
        for branch in moving:
            if branch.status is doing:
                promoted.update(a for a in new_path if visible[a].status is todo)
                for a in path(branch.parent_id):
                    if a in new_path or any(
                        c.parent_id == a
                        and c.status is doing
                        and c.id not in moving_ids
                        and c.id not in demoted
                        for c in visible.values()
                    ):
                        break
                    demoted.add(a)
        reparent = Reparent(
            tuple(asked), parent_id, tuple(sorted(promoted)), tuple(sorted(demoted))
        )
        if reparent.needs_confirm and confirmed != reparent.token:
            raise ReparentConfirmationNeededError(reparent)

        for promoted_id in reparent.promoted:
            visible[promoted_id].status = doing
        for demoted_id in reparent.demoted:
            visible[demoted_id].status = todo
        for branch in moving:
            branch.parent_id = parent_id
            others = [
                row for row in ([b for b in r if b is not branch] for r in rows) if row
            ]
            parent_row = next(i for i, row in enumerate(others) if parent in row)
            rows = _place(
                others, [[branch]], parent_row, with_descendants=with_descendants
            )
            sibling = _todo_sibling_above(rows, branch)
            if branch.status is doing and sibling is not None:
                rows = _put(rows, branch, sibling, below=False)
        for promoted_id in reversed(new_path):
            sibling = _todo_sibling_above(rows, visible[promoted_id])
            if promoted_id in reparent.promoted and sibling is not None:
                rows = _put(rows, visible[promoted_id], sibling, below=False)
        for demoted_id in reparent.demoted:
            sibling = _doing_sibling_below(rows, visible[demoted_id])
            if sibling is not None:
                rows = _put(rows, visible[demoted_id], sibling, below=True)
        session.commit()
        return reparent


def restore_branch(engine: sqlalchemy.Engine, branch_id: int, parent_id: int) -> None:
    """Take a branch out of the compost (see ``compost``) and put it under ``parent_id``.

    The branch may be a compost entry or a branch inside one; it takes its sub-branches along
    (nested entries stay in the compost). It gets a new row directly above the parent's row,
    with all its open sub-branches in rows directly above it (see ``_place``). Statuses stay
    as they are: the compost holds only to-do branches.

    Raises
    ------
    BranchNotFoundError, NotInCompostError, BranchPrunedError, BranchDoneError
        Nothing is changed. A parent that is not visible counts as pruned.
    """
    with db.write_session(engine, f"restore #{branch_id} → #{parent_id}") as session:
        branch = session.get(models.Branch, branch_id)
        if branch is None:
            raise BranchNotFoundError(branch_id)
        parent = session.get(models.Branch, parent_id)
        if parent is None:
            raise BranchNotFoundError(parent_id)
        rows = _rows(session)
        visible = {b.id for row in rows for b in row}
        if branch_id in visible:
            raise NotInCompostError(branch_id)
        if parent_id not in visible:
            raise BranchPrunedError(parent_id)
        if parent.status is models.Status.DONE:
            raise BranchDoneError(parent_id)

        branch.pruned_at = None
        branch.parent_id = parent_id
        others = [
            row
            for row in ([b for b in r if b is not branch] for r in _rows(session))
            if row
        ]
        parent_row = next(i for i, row in enumerate(others) if parent in row)
        _place(others, [[branch]], parent_row, with_descendants=True)
        session.commit()


def undo(engine: sqlalchemy.Engine, *, confirmed: str | None = None) -> history.Step:
    """Undo the newest change to the tree, whoever made it (see ``history.run``)."""
    with db.locked_session(engine) as session:
        return history.run(session, history.Direction.UNDO, confirmed)


def redo(engine: sqlalchemy.Engine, *, confirmed: str | None = None) -> history.Step:
    """Redo the oldest undone change (see ``history.run``)."""
    with db.locked_session(engine) as session:
        return history.run(session, history.Direction.REDO, confirmed)


def _descendant_ids(branch_id: int, rows: list[list[models.Branch]]) -> set[int]:
    children: dict[int, list[int]] = {}
    for row in rows:
        for b in row:
            if b.parent_id is not None:
                children.setdefault(b.parent_id, []).append(b.id)
    found: set[int] = set()
    pending = [branch_id]
    while pending:
        for child in children.get(pending.pop(), []):
            found.add(child)
            pending.append(child)
    return found


def _visible(branches: dict[int, models.Branch]) -> list[models.Branch]:
    """The branches drawn in the tree: not pruned and no pruned ancestor, highest priority
    first."""
    visible: dict[int, bool] = {}

    def is_visible(branch_id: int) -> bool:
        if branch_id not in visible:
            branch = branches.get(branch_id)
            if branch is None or branch.pruned_at is not None:
                visible[branch_id] = False
            else:
                visible[branch_id] = branch.parent_id is None or is_visible(
                    branch.parent_id
                )
        return visible[branch_id]

    return [
        b
        for b in sorted(branches.values(), key=lambda b: (b.rank, b.id))
        if is_visible(b.id)
    ]


def _rows(session: sqlalchemy.orm.Session) -> list[list[models.Branch]]:
    """Visible branches grouped by rank, top row first, each row ordered by id."""
    branches = {b.id: b for b in session.scalars(sqlalchemy.select(models.Branch))}
    rows: list[list[models.Branch]] = []
    for branch in _visible(branches):
        if rows and rows[-1][0].rank == branch.rank:
            rows[-1].append(branch)
        else:
            rows.append([branch])
    return rows


@dataclasses.dataclass(frozen=True)
class BranchView:
    """One line of the priority list. ``rank`` is renumbered over the listed branches: 0 is the
    highest priority."""

    rank: int
    id: int
    status: models.Status
    title: str
    parent_id: int | None
    estimate: models.Size | None = None


@dataclasses.dataclass(frozen=True)
class BranchRef:
    id: int
    title: str
    status: models.Status
    estimate: models.Size | None = None
    owned: bool = False


@dataclasses.dataclass(frozen=True)
class CommentView:
    id: int
    author: models.Actor
    text: str
    created_at: datetime.datetime


@dataclasses.dataclass(frozen=True)
class ThreadView:
    id: int
    comments: tuple[CommentView, ...]
    """Oldest first."""
    awaiting: bool
    """Whether a ``bonsai await`` is waiting for the user's reply on this thread."""


@dataclasses.dataclass(frozen=True)
class DocumentView:
    path: str
    state: models.DocumentState
    build: models.BuildMode | None


@dataclasses.dataclass(frozen=True)
class BranchDetails:
    id: int
    title: str
    goal: str
    details: str
    status: models.Status
    parent: BranchRef | None
    children: tuple[BranchRef, ...]
    """The branch's non-pruned children, highest priority first."""
    pruned: bool
    threads: tuple[ThreadView, ...]
    """Oldest first."""
    estimate: models.Size | None = None
    worked: datetime.timedelta = datetime.timedelta()
    """Agent time on the branch and its sub-branches (see ``spans.worked``)."""
    tokens: int = 0
    """Output tokens on the branch and its sub-branches (see ``spans.output_tokens``)."""
    cost: float = 0.0
    """API-equivalent dollars on the branch and its sub-branches (see ``spans.cost``)."""
    session_id: str | None = None
    """The Claude Code session that claimed the branch."""
    owned: bool = False
    owned_by: int | None = None
    """The nearest owned ancestor: its session changes this branch without asking."""
    held_by: str | None = None
    """The subagent whose running claim covers the branch."""
    design: DocumentView | None = None
    plan: DocumentView | None = None


@dataclasses.dataclass(frozen=True)
class CompostNode:
    branch: BranchRef
    parent_id: int | None
    rank: int
    """As it was when pruned: the order within an entry still holds."""
    children: tuple[CompostNode, ...]
    """Highest priority first, without pruned branches (they are entries of their own)."""


def compost(engine: sqlalchemy.Engine) -> list[CompostNode]:
    """Return the compost: every pruned branch with what it holds, newest prune first.

    A branch pruned inside an already pruned one, or before its ancestor was pruned, is an
    entry of its own.
    """
    with sqlalchemy.orm.Session(engine) as session:
        branches = list(
            session.scalars(sqlalchemy.select(models.Branch).order_by(*_by_priority()))
        )
    children: dict[int, list[models.Branch]] = {}
    for b in branches:
        if b.parent_id is not None and b.pruned_at is None:
            children.setdefault(b.parent_id, []).append(b)

    def node(b: models.Branch) -> CompostNode:
        return CompostNode(
            _ref(b),
            b.parent_id,
            b.rank,
            tuple(node(child) for child in children.get(b.id, [])),
        )

    pruned = sorted(
        (b for b in branches if b.pruned_at is not None),
        key=lambda b: (b.pruned_at, b.id),
        reverse=True,
    )
    return [node(b) for b in pruned]


def compost_layout_nodes(entry: CompostNode) -> list[layout.Node]:
    """The branches of one compost entry, for ``layout.layout_tree``, entry first.

    The entry keeps its old parent id, so the layout places it as a root but does not draw it
    as the trunk.
    """
    nodes: list[layout.Node] = []
    pending = [entry]
    while pending:
        current = pending.pop(0)
        ref = current.branch
        nodes.append(
            layout.Node(
                id=ref.id,
                parent_id=current.parent_id,
                title=ref.title,
                status=ref.status,
                rank=current.rank,
                estimate=ref.estimate,
            )
        )
        pending.extend(current.children)
    return nodes


def _ref(branch: models.Branch) -> BranchRef:
    return BranchRef(
        id=branch.id,
        title=branch.title,
        status=branch.status,
        estimate=branch.estimate,
        owned=branch.owned,
    )


def _by_priority() -> tuple[
    sqlalchemy.ColumnElement[int], sqlalchemy.ColumnElement[int]
]:
    return models.Branch.rank.asc(), models.Branch.id.asc()


def list_branches(
    engine: sqlalchemy.Engine, include_done: bool = False
) -> list[BranchView]:
    """Return the branches to do and doing (and done with ``include_done``), highest priority
    first. Only visible branches are listed (see ``tree_nodes``)."""
    statuses = {models.Status.TODO, models.Status.DOING}
    if include_done:
        statuses.add(models.Status.DONE)
    views: list[BranchView] = []
    with sqlalchemy.orm.Session(engine) as session:
        shown_rank = -1
        for row in _rows(session):
            listed = [branch for branch in row if branch.status in statuses]
            if listed:
                shown_rank += 1
            views.extend(
                BranchView(
                    shown_rank,
                    branch.id,
                    branch.status,
                    branch.title,
                    branch.parent_id,
                    branch.estimate,
                )
                for branch in listed
            )
    return views


def session_branch(
    engine: sqlalchemy.Engine, session_id: str
) -> tuple[int, str] | None:
    """Return the id and title of the branch ``session_id`` claimed, or None."""
    with sqlalchemy.orm.Session(engine) as session:
        branch = session.scalar(
            sqlalchemy.select(models.Branch).where(
                models.Branch.session_id == session_id
            )
        )
        return None if branch is None else (branch.id, branch.title)


def get_branch(engine: sqlalchemy.Engine, branch_id: int) -> BranchDetails:
    """Return one branch with its parent and children, whatever its status.

    Raises
    ------
    BranchNotFoundError
    """
    with sqlalchemy.orm.Session(engine) as session:
        return branch_details(session, branch_id)


def branch_details(session: sqlalchemy.orm.Session, branch_id: int) -> BranchDetails:
    """``get_branch`` read in ``session``.

    Raises
    ------
    BranchNotFoundError
    """
    branch = session.get(models.Branch, branch_id)
    if branch is None:
        raise BranchNotFoundError(branch_id)
    parent = (
        None
        if branch.parent_id is None
        else session.get(models.Branch, branch.parent_id)
    )
    children = session.scalars(
        sqlalchemy.select(models.Branch)
        .where(models.Branch.parent_id == branch_id, models.Branch.pruned_at.is_(None))
        .order_by(*_by_priority())
    )
    return BranchDetails(
        id=branch.id,
        title=branch.title,
        goal=branch.goal,
        details=branch.details,
        status=branch.status,
        parent=None if parent is None else _ref(parent),
        children=tuple(_ref(child) for child in children),
        pruned=branch.pruned_at is not None,
        threads=_threads(session, branch_id),
        estimate=branch.estimate,
        worked=spans.worked(session, branch_id),
        tokens=spans.output_tokens(session, branch_id),
        cost=spans.cost(session, branch_id),
        session_id=branch.session_id,
        owned=branch.owned,
        owned_by=ownership.owned_ancestor(session, branch.id),
        held_by=_held_agent(session, branch.id),
        design=None
        if branch.design_path is None or branch.design_state is None
        else DocumentView(branch.design_path, branch.design_state, None),
        plan=None
        if branch.plan_path is None or branch.plan_state is None
        else DocumentView(branch.plan_path, branch.plan_state, branch.plan_build),
    )


def _threads(session: sqlalchemy.orm.Session, branch_id: int) -> tuple[ThreadView, ...]:
    threads = session.scalars(
        sqlalchemy.select(models.Thread)
        .where(models.Thread.branch_id == branch_id)
        .order_by(models.Thread.id)
    ).all()
    comments = session.scalars(
        sqlalchemy.select(models.Comment)
        .join(models.Thread)
        .where(models.Thread.branch_id == branch_id)
        .order_by(models.Comment.id)
    )
    by_thread: dict[int, list[CommentView]] = {thread.id: [] for thread in threads}
    for comment in comments:
        by_thread[comment.thread_id].append(_comment_view(comment))
    return tuple(
        ThreadView(
            id=thread.id,
            comments=tuple(by_thread[thread.id]),
            awaiting=_awaiting(thread.awaiting_pid),
        )
        for thread in threads
    )


def _comment_view(comment: models.Comment) -> CommentView:
    return CommentView(
        id=comment.id,
        author=comment.author,
        text=comment.text,
        created_at=comment.created_at,
    )


def _awaiting(pid: int | None) -> bool:
    return pid is not None and db.process_alive(pid)


def tree_nodes(engine: sqlalchemy.Engine) -> list[layout.Node]:
    """Return the branches to draw in the tree: all statuses, without pruned branches and anything
    below them, highest priority first."""
    with sqlalchemy.orm.Session(engine) as session:
        return layout_nodes(session)


def layout_nodes(
    session: sqlalchemy.orm.Session,
    *,
    include: collections.abc.Set[int] = frozenset(),
) -> list[layout.Node]:
    """``tree_nodes`` read in ``session``; branches in ``include`` are kept even if pruned
    or below a pruned branch."""
    branches = {
        branch.id: branch
        for branch in session.scalars(sqlalchemy.select(models.Branch))
    }
    waiting = session.execute(
        sqlalchemy.select(models.Thread.branch_id, models.Thread.awaiting_pid).where(
            models.Thread.awaiting_pid.is_not(None)
        )
    )
    awaiting = {row.branch_id for row in waiting if _awaiting(row.awaiting_pid)}
    branch_waits = session.execute(
        sqlalchemy.select(models.Branch.id, models.SessionCursor.awaiting_pid).join(
            models.SessionCursor,
            models.SessionCursor.session_id == models.Branch.session_id,
        )
    )
    awaiting |= {row.id for row in branch_waits if _awaiting(row.awaiting_pid)}
    awaiting |= {
        b.id
        for b in branches.values()
        if models.DocumentState.WAITING in (b.design_state, b.plan_state)
    }
    shown = {b.id for b in _visible(branches)} | (include & branches.keys())
    return [
        layout.Node(
            id=g.id,
            parent_id=g.parent_id,
            title=g.title,
            status=g.status,
            rank=g.rank,
            awaiting=g.id in awaiting,
            estimate=g.estimate,
            owned=g.owned,
        )
        for g in sorted(branches.values(), key=lambda b: (b.rank, b.id))
        if g.id in shown
    ]


def edit_title(engine: sqlalchemy.Engine, branch_id: int, title: str) -> None:
    """Change a branch's title. Same rules as creating: not empty, a single line.

    Raises
    ------
    EmptyTitleError, InvalidTitleError, BranchNotFoundError, BranchPrunedError
        Nothing is changed.
    """
    _require_title(title)
    with db.write_session(engine, f"title #{branch_id}") as session:
        _editable_branch(session, branch_id).title = title
        session.commit()


def edit_goal(engine: sqlalchemy.Engine, branch_id: int, goal: str) -> None:
    """Change a branch's goal text (any text, including empty).

    Raises
    ------
    BranchNotFoundError, BranchPrunedError
        Nothing is changed.
    """
    with db.write_session(engine, f"goal #{branch_id}") as session:
        _editable_branch(session, branch_id).goal = goal
        session.commit()


def edit_details(
    engine: sqlalchemy.Engine, branch_id: int, details: str, *, append: bool = False
) -> None:
    """Change a branch's details (markdown, any text, including empty).

    With ``append``, ``details`` goes after the existing details, separated by a blank
    line.

    Raises
    ------
    BranchNotFoundError, BranchPrunedError
        Nothing is changed.
    """
    with db.write_session(engine, f"details #{branch_id}") as session:
        branch = _editable_branch(session, branch_id)
        if append and branch.details:
            details = f"{branch.details}\n\n{details}"
        branch.details = details
        session.commit()


def attach_document(
    engine: sqlalchemy.Engine, branch_id: int, document: str, path: str
) -> None:
    """Attach a design doc or plan (``document``, a ``models.Document`` value) at the repo
    ``path`` to a branch, waiting for the user's approval; replaces an attached one.

    Raises
    ------
    DesignNotApprovedError
        For a plan while the branch has a design that is not approved.
    BranchNotFoundError, BranchPrunedError
        Nothing is changed.
    """
    kind = models.Document(document)
    with db.write_session(engine, f"{kind} #{branch_id}") as session:
        branch = _editable_branch(session, branch_id)
        if kind == models.Document.DESIGN:
            branch.design_path = path
            branch.design_state = models.DocumentState.WAITING
        else:
            if branch.design_state not in (None, models.DocumentState.APPROVED):
                raise DesignNotApprovedError(branch_id)
            branch.plan_path = path
            branch.plan_state = models.DocumentState.WAITING
            branch.plan_build = None
        notes.mark_seen(session, branch, kind)
        session.commit()


def approve_document(
    engine: sqlalchemy.Engine,
    branch_id: int,
    document: models.Document,
    build: models.BuildMode | None = None,
    *,
    path: str | None = None,
) -> None:
    """Approve the branch's waiting design or plan; a plan needs ``build``. With ``path``
    (the one the user saw), only while the document is still at that path.

    Raises
    ------
    BuildModeError, DocumentNotWaitingError, DocumentChangedError, BranchNotFoundError,
    BranchPrunedError
        Nothing is changed.
    """
    if (build is None) == (document == models.Document.PLAN):
        raise BuildModeError(document)
    with db.write_session(engine, f"approve {document} #{branch_id}") as session:
        branch = _waiting_document(session, branch_id, document, path)
        if document == models.Document.DESIGN:
            branch.design_state = models.DocumentState.APPROVED
        else:
            branch.plan_state = models.DocumentState.APPROVED
            branch.plan_build = build
        session.commit()


def request_changes(
    engine: sqlalchemy.Engine,
    branch_id: int,
    document: models.Document,
    reason: str,
    *,
    path: str | None = None,
) -> int:
    """Send the branch's waiting design or plan back for changes; ``reason`` starts a
    thread on the branch (outside the undo history). Returns the thread's id. With
    ``path`` (the one the user saw), only while the document is still at that path.

    Raises
    ------
    EmptyCommentError, DocumentNotWaitingError, DocumentChangedError,
    BranchNotFoundError, BranchPrunedError
        Nothing is changed.
    """
    _require_comment(reason)
    with db.write_session(engine, f"changes {document} #{branch_id}") as session:
        branch = _waiting_document(session, branch_id, document, path)
        if document == models.Document.DESIGN:
            branch.design_state = models.DocumentState.CHANGES
        else:
            branch.plan_state = models.DocumentState.CHANGES
        session.commit()
    return start_thread(engine, branch_id, reason)


def _waiting_document(
    session: sqlalchemy.orm.Session,
    branch_id: int,
    document: models.Document,
    path: str | None,
) -> models.Branch:
    branch = _editable_branch(session, branch_id)
    state, current = (
        (branch.design_state, branch.design_path)
        if document == models.Document.DESIGN
        else (branch.plan_state, branch.plan_path)
    )
    if state != models.DocumentState.WAITING:
        raise DocumentNotWaitingError(branch_id, document)
    if path is not None and path != current:
        raise DocumentChangedError(branch_id, document)
    return branch


def _held_agent(session: sqlalchemy.orm.Session, branch_id: int) -> str | None:
    held = ownership.held_by(session, branch_id)
    return None if held is None else held[1]


def set_owned(engine: sqlalchemy.Engine, branch_id: int, owned: bool) -> None:
    """Mark a branch owned, or not: the session of an owned branch changes the branch and
    its descendants without asking. Marking it owned unlinks the sessions of its
    descendants (``notes.note`` tells them); marking it not owned ends the claims of
    subagents below it.

    Raises
    ------
    BranchNotFoundError, BranchPrunedError
        Nothing is changed.
    """
    label = f"owned #{branch_id}" if owned else f"not owned #{branch_id}"
    with db.write_session(engine, label) as session:
        branch = _editable_branch(session, branch_id)
        branch.owned = owned
        if not owned:
            ownership.end_claims(session, branch_id)
        if owned:
            every = list(session.scalars(sqlalchemy.select(models.Branch)))
            by_id = {b.id: b for b in every}
            for descendant_id in _descendant_ids(branch_id, [every]):
                by_id[descendant_id].session_id = None
            if branch.session_id is not None:
                session.flush()
                notes.baseline(session, branch.session_id)
        session.commit()


def edit_estimate(
    engine: sqlalchemy.Engine, branch_id: int, estimate: models.Size | None
) -> None:
    """Set a branch's estimate, or clear it with ``None``.

    Raises
    ------
    BranchNotFoundError, BranchPrunedError
        Nothing is changed.
    """
    with db.write_session(engine, f"estimate #{branch_id}") as session:
        _editable_branch(session, branch_id).estimate = estimate
        session.commit()


def start_thread(engine: sqlalchemy.Engine, branch_id: int, text: str) -> int:
    """Start a thread on a branch with its first comment; return the thread's id.

    Not recorded in the undo history.

    Raises
    ------
    EmptyCommentError, BranchNotFoundError, BranchPrunedError
        Nothing is changed.
    """
    _require_comment(text)
    with db.locked_session(engine) as session:
        _editable_branch(session, branch_id)
        thread = models.Thread(branch_id=branch_id)
        session.add(thread)
        session.flush()
        _add_comment(session, thread.id, text)
        session.commit()
        return thread.id


def reply(engine: sqlalchemy.Engine, thread_id: int, text: str) -> int:
    """Add a comment to a thread; return the comment's id.

    Not recorded in the undo history.

    Raises
    ------
    EmptyCommentError, ThreadNotFoundError, BranchPrunedError
        Nothing is changed.
    """
    _require_comment(text)
    with db.locked_session(engine) as session:
        thread = session.get(models.Thread, thread_id)
        if thread is None:
            raise ThreadNotFoundError(thread_id)
        _editable_branch(session, thread.branch_id)
        comment = _add_comment(session, thread_id, text)
        session.commit()
        return comment.id


def await_reply(
    engine: sqlalchemy.Engine, thread_id: int, *, poll_seconds: float = 0.5
) -> tuple[CommentView, ...]:
    """Wait until the user replies on a thread; return the user's new comments, oldest first.

    New comments are the user's comments after the thread's last agent comment. If there
    are some already, returns them at once. While waiting, the thread's ``awaiting_pid``
    holds this process's pid, so the UI shows that the agent is waiting; it is cleared on
    every exit unless another await has taken it over. No timeout.

    Raises
    ------
    ThreadNotFoundError
        Nothing is changed.
    BranchPrunedError
        If the thread's branch is pruned, at the start or while waiting.
    """
    pid = os.getpid()
    # Commits from other connections change ``data_version`` (as in the web's event
    # stream). Its starting value is read before the first check, so a reply committed
    # between the check and the loop still changes it.
    with engine.connect() as watcher:
        version = db.data_version(watcher)
        with db.locked_session(engine) as session:
            replies = _new_replies(session, thread_id)
            if replies:
                return replies
            session.execute(
                sqlalchemy.update(models.Thread)
                .where(models.Thread.id == thread_id)
                .values(awaiting_pid=pid)
            )
            session.commit()
        try:
            while True:
                version = db.wait_for_commit(watcher, version, poll_seconds)
                with sqlalchemy.orm.Session(engine) as session:
                    replies = _new_replies(session, thread_id)
                if replies:
                    return replies
        finally:
            with db.locked_session(engine) as session:
                session.execute(
                    sqlalchemy.update(models.Thread)
                    .where(
                        models.Thread.id == thread_id,
                        models.Thread.awaiting_pid == pid,
                    )
                    .values(awaiting_pid=None)
                )
                session.commit()


def _new_replies(
    session: sqlalchemy.orm.Session, thread_id: int
) -> tuple[CommentView, ...]:
    """The user's comments after the thread's last agent comment, oldest first."""
    thread = session.get(models.Thread, thread_id)
    if thread is None:
        raise ThreadNotFoundError(thread_id)
    _editable_branch(session, thread.branch_id)
    last_agent = (
        sqlalchemy.select(sqlalchemy.func.max(models.Comment.id))
        .where(
            models.Comment.thread_id == thread_id,
            models.Comment.author == models.Actor.AGENT,
        )
        .scalar_subquery()
    )
    comments = session.scalars(
        sqlalchemy.select(models.Comment)
        .where(
            models.Comment.thread_id == thread_id,
            models.Comment.author == models.Actor.USER,
            models.Comment.id > sqlalchemy.func.coalesce(last_agent, 0),
        )
        .order_by(models.Comment.id)
    )
    return tuple(_comment_view(comment) for comment in comments)


def local_time(utc: datetime.datetime) -> datetime.datetime:
    """A stored (naive UTC) time in the local time zone."""
    return utc.replace(tzinfo=datetime.UTC).astimezone()


def thread_branch(engine: sqlalchemy.Engine, thread_id: int) -> int | None:
    """The id of the branch a thread is on, or None if there is no such thread."""
    with sqlalchemy.orm.Session(engine) as session:
        thread = session.get(models.Thread, thread_id)
        return None if thread is None else thread.branch_id


def _require_comment(text: str) -> None:
    if not text.strip():
        raise EmptyCommentError


def _add_comment(
    session: sqlalchemy.orm.Session, thread_id: int, text: str
) -> models.Comment:
    comment = models.Comment(
        thread_id=thread_id, author=history.actor(session), text=text
    )
    session.add(comment)
    session.flush()
    return comment


def _editable_branch(session: sqlalchemy.orm.Session, branch_id: int) -> models.Branch:
    """The branch, if it exists and is visible (see ``tree_nodes``)."""
    branch = session.get(models.Branch, branch_id)
    if branch is None:
        raise BranchNotFoundError(branch_id)
    if not any(branch in row for row in _rows(session)):
        raise BranchPrunedError(branch_id)
    return branch


def start_turn(engine: sqlalchemy.Engine, session_id: str) -> None:
    """Start timing an agent turn of ``session_id`` on its branch (see ``spans.start_turn``)."""
    with db.locked_session(engine) as session:
        spans.start_turn(session, session_id)
        session.commit()


def end_turn(
    engine: sqlalchemy.Engine,
    session_id: str,
    transcript_path: pathlib.Path | None = None,
) -> None:
    """Stop timing the agent turn of ``session_id``; record its tokens from
    ``transcript_path`` (see ``spans.end_turn``)."""
    with db.locked_session(engine) as session:
        spans.end_turn(session, session_id, transcript_path)
        session.commit()


def progress(
    engine: sqlalchemy.Engine, session_id: str, transcript_path: pathlib.Path
) -> None:
    """Record the tokens of the running turn of ``session_id`` so far from
    ``transcript_path`` (see ``spans.progress``)."""
    with db.locked_session(engine) as session:
        spans.progress(session, session_id, transcript_path)
        session.commit()


def record_agent(
    engine: sqlalchemy.Engine,
    session_id: str,
    agent_id: str,
    transcript_path: pathlib.Path,
) -> None:
    """Record the tokens of subagent ``agent_id`` of ``session_id`` from
    ``transcript_path`` (see ``spans.record_agent``)."""
    with db.locked_session(engine) as session:
        spans.record_agent(session, session_id, agent_id, transcript_path)
        session.commit()


def end_agent(engine: sqlalchemy.Engine, session_id: str, agent_id: str) -> None:
    """Subagent ``agent_id`` of ``session_id`` stopped: the sub-tree it held goes back to
    the main thread (see ``ownership.end_agent``)."""
    with db.locked_session(engine) as session:
        ownership.end_agent(session, session_id, agent_id)
        session.commit()


def format_work(worked: datetime.timedelta, tokens: int, cost: float = 0.0) -> str:
    """Agent time, output tokens and cost, e.g. ``1h 5m · 1.4M tokens · $1.24``; parts that
    are zero are left out, ``-`` when all are."""
    parts = [format_worked(worked)] if worked else []
    if tokens:
        parts.append(f"{format_tokens(tokens)} tokens")
    if cost:
        parts.append(format_cost(cost))
    return " · ".join(parts) or "-"


def format_cost(cost: float) -> str:
    """Dollars as ``$1.24``, or ``<$0.01`` below a cent."""
    if cost < 0.01:
        return "<$0.01"
    return f"${cost:.2f}"


def format_tokens(tokens: int) -> str:
    """A token count as ``<1k``, ``12k`` or ``1.4M`` (rounded half up)."""
    if tokens < 1_000:
        return "<1k"
    if tokens < 999_500:
        return f"{(tokens + 500) // 1_000}k"
    return f"{tokens / 1_000_000:.1f}M"


def format_worked(worked: datetime.timedelta) -> str:
    """Agent time as ``<1m``, ``45m`` or ``1h 5m``."""
    minutes = int(worked.total_seconds() // 60)
    if minutes == 0:
        return "<1m"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes}m" if hours else f"{minutes}m"
