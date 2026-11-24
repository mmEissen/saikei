"""Shared actions. The CLI and the web UI both call these; neither holds logic of its own."""

import dataclasses
import datetime
import enum
import hashlib
import os
import pathlib
import unicodedata

import sqlalchemy
import sqlalchemy.orm

import saikei
from saikei import db, layout, models


def version() -> str:
    """Return the installed saikei version."""
    return saikei.__version__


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


class TrunkPruneError(Exception):
    def __init__(self) -> None:
        super().__init__("the trunk cannot be pruned")


class SameBranchMoveError(ValueError):
    def __init__(self) -> None:
        super().__init__("a branch cannot be moved relative to itself")


def create_branch(
    engine: sqlalchemy.Engine, parent_id: int, title: str, goal: str = ""
) -> int:
    """Branch a new to-do sub-branch off ``parent_id`` and return its id.

    The new branch ranks directly above its parent: every branch ranked higher than the parent
    moves up one step, keeping their order and ties, and the new branch takes the freed step.

    Raises
    ------
    EmptyTitleError, BranchNotFoundError, BranchPrunedError, BranchDoneError
        Nothing is changed.
    """
    _require_title(title)
    with db.write_session(engine) as session:
        parent = session.get(models.Branch, parent_id)
        if parent is None:
            raise BranchNotFoundError(parent_id)
        if parent.pruned_at is not None:
            raise BranchPrunedError(parent_id)
        if parent.status is models.Status.DONE:
            raise BranchDoneError(parent_id)
        session.execute(
            sqlalchemy.update(models.Branch)
            .where(models.Branch.rank < parent.rank)
            .values(rank=models.Branch.rank - 1)
        )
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
    TIE = "tie"
    """Into the target's row."""


@dataclasses.dataclass(frozen=True)
class MoveResult:
    message: str | None
    """None when placed as asked; otherwise why the branch ended up elsewhere."""


def move_branch(
    engine: sqlalchemy.Engine, branch_id: int, placement: Placement, target_id: int
) -> MoveResult:
    """Move a branch relative to ``target_id``'s row.

    Only visible branches (see ``tree_nodes``) take part; a row is a distinct rank among them.
    Two clamps keep the tree valid: the branch goes no lower than directly above its parent's
    row and no higher than directly below the lowest done row. Descendants that end up at or
    below the branch are lifted into new rows directly above it, keeping their order and ties;
    every other branch keeps its row. Visible branches are renumbered (rank = row index),
    others keep their rank.

    Raises
    ------
    BranchNotFoundError, SameBranchMoveError, BranchPrunedError, TrunkMoveError,
    DoneBranchMoveError
        Nothing is changed. Not visible counts as pruned.
    """
    with db.write_session(engine) as session:
        branch = session.get(models.Branch, branch_id)
        target = session.get(models.Branch, target_id)
        if branch is None:
            raise BranchNotFoundError(branch_id)
        if target is None:
            raise BranchNotFoundError(target_id)
        if branch_id == target_id:
            raise SameBranchMoveError
        rows = _rows(session)
        visible = {b.id for row in rows for b in row}
        for checked in (branch, target):
            if checked.id not in visible:
                raise BranchPrunedError(checked.id)
        if branch.parent_id is None:
            raise TrunkMoveError
        for checked in (branch, target):
            if checked.status is models.Status.DONE:
                raise DoneBranchMoveError(checked.id)

        rows = [
            row for row in ([b for b in r if b.id != branch_id] for r in rows) if row
        ]
        row_index = {b.id: index for index, row in enumerate(rows) for b in row}
        parent_row = row_index[branch.parent_id]
        lowest_done_row = max(
            (
                index
                for index, row in enumerate(rows)
                if any(b.status is models.Status.DONE for b in row)
            ),
            default=-1,
        )
        target_row = row_index[target_id]
        # A tie lands in row `target_row`; a new row is inserted before row `position`.
        tie = placement is Placement.TIE
        position = target_row + 1 if placement is Placement.BELOW else target_row
        message: str | None = None
        if target_row <= lowest_done_row if tie else position <= lowest_done_row:
            tie, position = False, lowest_done_row + 1
            message = "placed directly below the done branches"
        if target_row >= parent_row if tie else position > parent_row:
            tie, position = False, parent_row
            message = f"placed directly above parent #{branch.parent_id}"
        _place(rows, branch, target_row if tie else position, tie=tie)
        session.commit()
        return MoveResult(message)


def _place(
    rows: list[list[models.Branch]], branch: models.Branch, row: int, *, tie: bool
) -> None:
    """Put ``branch`` into ``rows[row]`` (``tie``) or a new row before index ``row``, then
    lift its descendants at or below it into new rows directly above it (keeping their order
    and ties) and renumber every row (rank = row index). ``rows`` must not hold ``branch``.
    """
    if tie:
        rows[row].append(branch)
    else:
        rows.insert(row, [branch])

    descendants = _descendant_ids(branch.id, rows)
    lifted: list[list[models.Branch]] = []
    for current in rows[row:]:
        moving = [b for b in current if b.id in descendants]
        if moving:
            lifted.append(moving)
            current[:] = [b for b in current if b.id not in descendants]
    placed = rows[:row] + lifted + [current for current in rows[row:] if current]

    for index, current in enumerate(placed):
        for b in current:
            b.rank = index


class Direction(enum.StrEnum):
    UP = "up"
    """A new row directly above the next row up."""
    DOWN = "down"
    """A new row directly below the next row down."""
    TIE_UP = "tie-up"
    """Into the next row up."""


def step_branch(
    engine: sqlalchemy.Engine, branch_id: int, direction: Direction
) -> MoveResult:
    """Move a branch one row, relative to the neighbouring row; see ``move_branch``.

    The done rows count as the top: stepping up into them, or past the top or bottom row,
    changes nothing and says so.

    Raises
    ------
    BranchNotFoundError, BranchPrunedError, TrunkMoveError, DoneBranchMoveError
        Nothing is changed.
    """
    with sqlalchemy.orm.Session(engine) as session:
        branch = session.get(models.Branch, branch_id)
        if branch is None:
            raise BranchNotFoundError(branch_id)
        rows = _rows(session)
        own_row = next((index for index, row in enumerate(rows) if branch in row), None)
        if own_row is None:
            raise BranchPrunedError(branch_id)
        if branch.parent_id is None:
            raise TrunkMoveError
        if branch.status is models.Status.DONE:
            raise DoneBranchMoveError(branch_id)
        # Rows holding only the branch's own descendants are skipped: stepping past them
        # would lift them straight back above the branch and change nothing.
        descendants = _descendant_ids(branch_id, rows)
        step = 1 if direction is Direction.DOWN else -1
        neighbour_row = own_row + step
        target_id: int | None = None
        while 0 <= neighbour_row < len(rows):
            row = rows[neighbour_row]
            if any(b.status is models.Status.DONE for b in row):
                break
            others = [b for b in row if b.id not in descendants]
            if others:
                target_id = others[0].id
                break
            neighbour_row += step
        if target_id is None:
            edge = "bottom" if direction is Direction.DOWN else "top"
            return MoveResult(f"already at the {edge}")
    placement = {
        Direction.UP: Placement.ABOVE,
        Direction.DOWN: Placement.BELOW,
        Direction.TIE_UP: Placement.TIE,
    }[direction]
    # A separate transaction: move_branch re-checks everything, so a change in between at
    # worst moves relative to a slightly older neighbour.
    return move_branch(engine, branch_id, placement, target_id)


class OpenChildrenError(Exception):
    def __init__(self, branch_id: int, child_ids: list[int]) -> None:
        listed = ", ".join(f"#{child_id}" for child_id in child_ids)
        super().__init__(f"branch {branch_id} has open sub-branches {listed}")


@dataclasses.dataclass(frozen=True)
class StatusChange:
    """What ``set_status`` does (or would do) to the tree."""

    branch_id: int
    status: models.Status
    moves: bool
    """The branch's row changes."""
    promoted: tuple[int, ...]
    """Ancestors going from to-do to doing, ascending ids."""
    demoted: tuple[int, ...]
    """Branches going from doing to to-do, ascending ids."""

    @property
    def needs_confirm(self) -> bool:
        return self.status is models.Status.DOING and (self.moves or bool(self.demoted))

    @property
    def token(self) -> str:
        """Short fingerprint: equal changes have equal tokens."""
        fields = (
            self.branch_id,
            self.status.value,
            self.moves,
            self.promoted,
            self.demoted,
        )
        return hashlib.sha256(repr(fields).encode()).hexdigest()[:8]

    @property
    def summary(self) -> str:
        def listed(ids: tuple[int, ...]) -> str:
            return ", ".join(f"#{branch_id}" for branch_id in ids)

        parts: list[str] = []
        if self.moves:
            where = (
                "below the done branches"
                if self.status is models.Status.DONE
                else "to top priority"
            )
            parts.append(f"#{self.branch_id} moves {where}")
        if self.promoted:
            parts.append(f"{listed(self.promoted)} now doing")
        if self.demoted:
            parts.append(f"{listed(self.demoted)} back to todo")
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
) -> StatusChange:
    """Set a branch's status, keeping the priority rules true, and return what changed.

    - Doing: the branch moves to the top open row (directly below the done rows) unless every
      open row above it holds only its descendants; its to-do ancestors become doing; every
      other doing branch outside its path to the trunk and its subtree becomes to-do.
    - Done: needs every visible child done; the branch gets its own row directly below the
      done rows.
    - Reopening (done to to-do/doing): needs the parent open; the branch moves to the top
      open row.
    - Doing to to-do: its doing descendants become to-do too; nothing moves.

    The trunk never moves. Only visible branches (see ``tree_nodes``) take part. The same
    status as now changes nothing.

    Raises
    ------
    ConfirmationNeededError
        The change ``needs_confirm`` and ``confirmed`` is not its ``token``.
    BranchNotFoundError, BranchPrunedError, OpenChildrenError, BranchDoneError
        Nothing is changed. Not visible counts as pruned.
    """
    done, doing, todo = models.Status.DONE, models.Status.DOING, models.Status.TODO
    with db.write_session(engine) as session:
        branch = session.get(models.Branch, branch_id)
        if branch is None:
            raise BranchNotFoundError(branch_id)
        rows = _rows(session)
        own_row = next((index for index, row in enumerate(rows) if branch in row), None)
        if own_row is None:
            raise BranchPrunedError(branch_id)
        if branch.status is status:
            return StatusChange(branch_id, status, False, (), ())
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
        if branch.parent_id is None or (status is todo and branch.status is doing):
            moves = False
        elif status is done:
            moves = bool(row_mates) or any(b.status is not done for b in above)
        else:
            below = [b for row in rows[own_row + 1 :] for b in row]
            top = all(
                b.status is done or b.id in descendants for b in above
            ) and not any(b.status is done for b in row_mates + below)
            moves = not top

        promoted: list[int] = []
        demoted: list[int] = []
        if status is doing:
            promoted = [a for a in ancestors if visible[a].status is todo]
            demoted = [
                b.id
                for b in visible.values()
                if b.status is doing
                and b.id != branch_id
                and b.id not in ancestors
                and b.id not in descendants
            ]
        elif status is todo:
            demoted = [d for d in descendants if visible[d].status is doing]
        change = StatusChange(
            branch_id, status, moves, tuple(sorted(promoted)), tuple(sorted(demoted))
        )
        if change.needs_confirm and confirmed != change.token:
            raise ConfirmationNeededError(change)

        branch.status = status
        for promoted_id in change.promoted:
            visible[promoted_id].status = doing
        for demoted_id in change.demoted:
            visible[demoted_id].status = todo
        if moves:
            others = [
                row for row in ([b for b in r if b is not branch] for r in rows) if row
            ]
            lowest_done_row = max(
                (
                    index
                    for index, row in enumerate(others)
                    if any(b.status is done for b in row)
                ),
                default=-1,
            )
            _place(others, branch, lowest_done_row + 1, tie=False)
        session.commit()
        return change


@dataclasses.dataclass(frozen=True)
class Prune:
    """What ``prune_branch`` does (or would do) to the tree."""

    branch_id: int
    descendants: tuple[int, ...]
    """Visible branches below it, pruned along with it, ascending ids."""

    @property
    def token(self) -> str:
        """Short fingerprint: equal prunes have equal tokens."""
        fields = (self.branch_id, self.descendants)
        return hashlib.sha256(repr(fields).encode()).hexdigest()[:8]

    @property
    def summary(self) -> str:
        if not self.descendants:
            return f"prunes #{self.branch_id}"
        listed = ", ".join(f"#{branch_id}" for branch_id in self.descendants)
        return f"prunes #{self.branch_id} and sub-branches {listed}"


class PruneConfirmationNeededError(Exception):
    """Pruning is not confirmed with the prune's token; nothing was changed."""

    def __init__(self, prune: Prune) -> None:
        super().__init__(prune.summary)
        self.prune = prune


def prune_branch(
    engine: sqlalchemy.Engine, branch_id: int, *, confirmed: str | None = None
) -> Prune:
    """Prune a branch: it and everything below it leave the tree for good.

    Only the branch itself is marked; its descendants are hidden by the pruned ancestor (see
    ``tree_nodes``). Statuses and ranks stay as they are. Every prune needs ``confirmed`` to
    be its ``token``, which covers the sub-branches too, so a token goes stale when the
    subtree changes.

    Raises
    ------
    PruneConfirmationNeededError
        ``confirmed`` is not the prune's ``token``.
    BranchNotFoundError, BranchPrunedError, TrunkPruneError
        Nothing is changed. Not visible counts as pruned.
    """
    with db.write_session(engine) as session:
        branch = session.get(models.Branch, branch_id)
        if branch is None:
            raise BranchNotFoundError(branch_id)
        rows = _rows(session)
        if not any(branch in row for row in rows):
            raise BranchPrunedError(branch_id)
        if branch.parent_id is None:
            raise TrunkPruneError()
        prune = Prune(branch_id, tuple(sorted(_descendant_ids(branch_id, rows))))
        if confirmed != prune.token:
            raise PruneConfirmationNeededError(prune)
        branch.pruned_at = datetime.datetime.now(datetime.UTC).replace(tzinfo=None)
        session.commit()
        return prune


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
    highest priority, tied branches share a number."""

    rank: int
    id: int
    status: models.Status
    title: str
    parent_id: int | None


@dataclasses.dataclass(frozen=True)
class BranchRef:
    id: int
    title: str


@dataclasses.dataclass(frozen=True)
class BranchDetails:
    id: int
    title: str
    goal: str
    status: models.Status
    parent_id: int | None
    parent_title: str | None
    children: tuple[BranchRef, ...]
    """The branch's non-pruned children, highest priority first."""
    pruned: bool


def _by_priority() -> tuple[
    sqlalchemy.ColumnElement[int], sqlalchemy.ColumnElement[int]
]:
    return models.Branch.rank.asc(), models.Branch.id.asc()


def list_branches(
    engine: sqlalchemy.Engine, include_done: bool = False
) -> list[BranchView]:
    """Return the branches to do and doing (and done with ``include_done``), highest priority
    first. Pruned branches are left out."""
    statuses = [models.Status.TODO, models.Status.DOING]
    if include_done:
        statuses.append(models.Status.DONE)
    query = (
        sqlalchemy.select(models.Branch)
        .where(models.Branch.pruned_at.is_(None), models.Branch.status.in_(statuses))
        .order_by(*_by_priority())
    )
    views: list[BranchView] = []
    with sqlalchemy.orm.Session(engine) as session:
        previous_rank: int | None = None
        shown_rank = -1
        for branch in session.scalars(query):
            if branch.rank != previous_rank:
                shown_rank += 1
                previous_rank = branch.rank
            views.append(
                BranchView(
                    shown_rank, branch.id, branch.status, branch.title, branch.parent_id
                )
            )
    return views


def get_branch(engine: sqlalchemy.Engine, branch_id: int) -> BranchDetails:
    """Return one branch with its parent and children, whatever its status.

    Raises
    ------
    BranchNotFoundError
    """
    with sqlalchemy.orm.Session(engine) as session:
        branch = session.get(models.Branch, branch_id)
        if branch is None:
            raise BranchNotFoundError(branch_id)
        parent = (
            None
            if branch.parent_id is None
            else session.get(models.Branch, branch.parent_id)
        )
        children = session.execute(
            sqlalchemy.select(models.Branch.id, models.Branch.title)
            .where(
                models.Branch.parent_id == branch_id, models.Branch.pruned_at.is_(None)
            )
            .order_by(*_by_priority())
        )
        return BranchDetails(
            id=branch.id,
            title=branch.title,
            goal=branch.goal,
            status=branch.status,
            parent_id=branch.parent_id,
            parent_title=None if parent is None else parent.title,
            children=tuple(BranchRef(id=row.id, title=row.title) for row in children),
            pruned=branch.pruned_at is not None,
        )


def tree_nodes(engine: sqlalchemy.Engine) -> list[layout.Node]:
    """Return the branches to draw in the tree: all statuses, without pruned branches and anything
    below them, highest priority first."""
    with sqlalchemy.orm.Session(engine) as session:
        branches = {
            branch.id: branch
            for branch in session.scalars(sqlalchemy.select(models.Branch))
        }
    return [
        layout.Node(
            id=g.id, parent_id=g.parent_id, title=g.title, status=g.status, rank=g.rank
        )
        for g in _visible(branches)
    ]


def edit_title(engine: sqlalchemy.Engine, branch_id: int, title: str) -> None:
    """Change a branch's title. Same rules as creating: not empty, a single line.

    Raises
    ------
    EmptyTitleError, InvalidTitleError, BranchNotFoundError, BranchPrunedError
        Nothing is changed.
    """
    _require_title(title)
    with db.write_session(engine) as session:
        _editable_branch(session, branch_id).title = title
        session.commit()


def edit_goal(engine: sqlalchemy.Engine, branch_id: int, goal: str) -> None:
    """Change a branch's goal text (any text, including empty).

    Raises
    ------
    BranchNotFoundError, BranchPrunedError
        Nothing is changed.
    """
    with db.write_session(engine) as session:
        _editable_branch(session, branch_id).goal = goal
        session.commit()


def _editable_branch(session: sqlalchemy.orm.Session, branch_id: int) -> models.Branch:
    branch = session.get(models.Branch, branch_id)
    if branch is None:
        raise BranchNotFoundError(branch_id)
    if branch.pruned_at is not None:
        raise BranchPrunedError(branch_id)
    return branch
