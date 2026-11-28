"""The undo history: every write session is recorded as one ``models.Change``.

``track`` hooks a session so that, at commit, the before and after images of every row it
inserted, updated or deleted are stored as one entry. Images are raw rows read from the
database, so effects the caller never looked at (rank renumbering, promotions) are in it,
and any mapped table is covered without code of its own.
"""

import collections.abc
import dataclasses
import datetime
import enum
import hashlib
import typing

import sqlalchemy
import sqlalchemy.event
import sqlalchemy.orm

from saikei import models

_ACTOR_OPTION = "saikei_actor"
"""Engine execution option naming the ``models.Actor`` whose writes the engine makes."""

type Image = dict[str, object]
"""A row as JSON values, by column name."""


class BulkWriteError(Exception):
    """A bulk UPDATE/DELETE/INSERT statement in a recorded session: the history cannot see
    which rows it changes. Load the rows and change them instead."""

    def __init__(self) -> None:
        super().__init__(
            "bulk write statements bypass the undo history; change loaded rows instead"
        )


def actor_option(actor: models.Actor) -> dict[str, object]:
    """Execution options that make an engine's writes count as ``actor``'s."""
    return {_ACTOR_OPTION: actor.value}


def actor(session: sqlalchemy.orm.Session) -> models.Actor:
    """Whose writes ``session`` makes (the agent unless the engine says otherwise)."""
    value = session.connection().get_execution_options().get(_ACTOR_OPTION)
    return models.Actor(value) if value is not None else models.Actor.AGENT


@dataclasses.dataclass
class _Captured:
    table: sqlalchemy.Table
    key: Image
    before: Image | None


def track(session: sqlalchemy.orm.Session, label: str) -> None:
    """Record what ``session`` changes, at each commit, as one entry named ``label``.

    A commit that leaves every row as it was records nothing. A recorded entry deletes the
    undone entries (redo is gone).

    Raises
    ------
    BulkWriteError
        On executing a bulk write statement in ``session``.
    """
    captured: dict[tuple[str, tuple[object, ...]], _Captured] = {}

    def capture(obj: object, *, inserted: bool) -> None:
        mapper = sqlalchemy.inspect(obj).mapper
        table = typing.cast("sqlalchemy.Table", mapper.local_table)
        if table.name == "change":
            return
        values: list[object] = list(mapper.primary_key_from_instance(obj))
        columns: list[sqlalchemy.Column[object]] = list(table.primary_key)
        key = {
            column.name: value for column, value in zip(columns, values, strict=True)
        }
        identity = (table.name, tuple(values))
        if identity not in captured:
            before = None if inserted else _read(session, table, key)
            captured[identity] = _Captured(table, _encode(key), before)

    @sqlalchemy.event.listens_for(session, "before_flush")
    def before_flush(
        flushing: sqlalchemy.orm.Session, _context: object, _instances: object
    ) -> None:
        for obj in [*flushing.dirty, *flushing.deleted]:
            capture(obj, inserted=False)

    @sqlalchemy.event.listens_for(session, "after_flush")
    def after_flush(flushed: sqlalchemy.orm.Session, _context: object) -> None:
        for obj in flushed.new:
            capture(obj, inserted=True)

    @sqlalchemy.event.listens_for(session, "before_commit")
    def before_commit(committing: sqlalchemy.orm.Session) -> None:
        # Releasing a savepoint fires before_commit too: the step is the outer commit.
        if committing.in_nested_transaction():
            return
        committing.flush()
        rows: list[Image] = []
        for entry in captured.values():
            after = _read(committing, entry.table, _decode(entry.table, entry.key))
            if after != entry.before:
                rows.append(
                    {
                        "table": entry.table.name,
                        "key": entry.key,
                        "before": entry.before,
                        "after": after,
                    }
                )
        captured.clear()
        if not rows:
            return
        connection = committing.connection()
        # Core statements on the connection: the ORM hooks above never see them.
        connection.execute(sqlalchemy.delete(models.Change).where(models.Change.undone))
        connection.execute(
            sqlalchemy.insert(models.Change).values(
                label=label, actor=actor(committing), rows=rows
            )
        )

    @sqlalchemy.event.listens_for(session, "after_rollback")
    def after_rollback(_session: sqlalchemy.orm.Session) -> None:
        captured.clear()

    @sqlalchemy.event.listens_for(session, "do_orm_execute")
    def do_orm_execute(state: sqlalchemy.orm.ORMExecuteState) -> None:
        if state.is_update or state.is_delete or state.is_insert:
            raise BulkWriteError


def _read(
    session: sqlalchemy.orm.Session, table: sqlalchemy.Table, key: dict[str, object]
) -> Image | None:
    """The row's current image, or None if there is no such row."""
    condition = sqlalchemy.and_(
        *(table.c[name] == value for name, value in key.items())
    )
    row = (
        session.connection()
        .execute(sqlalchemy.select(table).where(condition))
        .mappings()
        .first()
    )
    return None if row is None else _encode(dict(row))


def _encode(row: dict[str, object]) -> Image:
    encoded: Image = {}
    for name, value in row.items():
        if isinstance(value, datetime.datetime):
            encoded[name] = value.isoformat()
        elif isinstance(value, enum.Enum):
            encoded[name] = value.value
        else:
            encoded[name] = value
    return encoded


def _decode(table: sqlalchemy.Table, image: Image) -> dict[str, object]:
    decoded: dict[str, object] = {}
    for name, value in image.items():
        column_type = table.c[name].type
        if value is not None and isinstance(column_type, sqlalchemy.DateTime):
            assert isinstance(value, str)
            decoded[name] = datetime.datetime.fromisoformat(value)
        elif (
            value is not None
            and isinstance(column_type, sqlalchemy.Enum)
            and column_type.enum_class is not None
        ):
            decoded[name] = column_type.enum_class(value)
        else:
            decoded[name] = value
    return decoded


class Direction(enum.StrEnum):
    UNDO = "undo"
    REDO = "redo"


@dataclasses.dataclass(frozen=True)
class Step:
    """One undo or redo of a history entry."""

    direction: Direction
    entry_id: int
    label: str
    actor: models.Actor

    @property
    def token(self) -> str:
        """Short fingerprint: goes stale when the history moves on."""
        fields = (self.entry_id, self.direction.value)
        return hashlib.sha256(repr(fields).encode()).hexdigest()[:8]

    @property
    def summary(self) -> str:
        done = "undid" if self.direction is Direction.UNDO else "redid"
        return f"{done}: {self.label} ({self.actor.value})"


class NothingToUndoError(Exception):
    def __init__(self) -> None:
        super().__init__("nothing to undo")


class NothingToRedoError(Exception):
    def __init__(self) -> None:
        super().__init__("nothing to redo")


class StepRefusedError(Exception):
    """The step cannot be taken; nothing is changed."""


class HistoryMismatchError(StepRefusedError):
    """The rows are not as the entry left them: something wrote outside the history."""

    def __init__(self, step: Step) -> None:
        super().__init__(
            f"cannot {step.direction.value} “{step.label}”: the tree changed outside the history"
        )
        self.step = step


class BranchHasWorkError(StepRefusedError):
    """The step would delete a branch with recorded work time; undo never changes time."""

    def __init__(self, step: Step, branch_id: int) -> None:
        super().__init__(
            f"cannot {step.direction.value} “{step.label}”: branch #{branch_id} has recorded"
            " work time"
        )
        self.step = step
        self.branch_id = branch_id


class BranchHasThreadsError(StepRefusedError):
    """The step would delete a branch that has threads; threads are never deleted."""

    def __init__(self, step: Step, branch_id: int) -> None:
        super().__init__(
            f"cannot {step.direction.value} “{step.label}”: branch #{branch_id} has comments"
        )
        self.step = step
        self.branch_id = branch_id


class StepConfirmationNeededError(Exception):
    """The agent is taking back the user's change and has not confirmed with its token."""

    def __init__(self, step: Step) -> None:
        super().__init__(f"{step.direction.value} {step.label} ({step.actor.value})")
        self.step = step


def run(
    session: sqlalchemy.orm.Session, direction: Direction, confirmed: str | None
) -> Step:
    """Undo the newest entry or redo the oldest undone one, in a locked, untracked session.

    The agent needs ``confirmed`` to be the step's ``token`` to take back the user's entry.
    Undo and redo are not entries themselves; they flip the entry's ``undone`` flag.

    Raises
    ------
    NothingToUndoError, NothingToRedoError, StepConfirmationNeededError, HistoryMismatchError
        Nothing is changed.
    """
    undo = direction is Direction.UNDO
    query = sqlalchemy.select(models.Change).where(models.Change.undone.is_(not undo))
    order = models.Change.id.desc() if undo else models.Change.id.asc()
    change = session.scalars(query.order_by(order).limit(1)).first()
    if change is None:
        raise NothingToUndoError if undo else NothingToRedoError
    step = Step(direction, change.id, change.label, change.actor)
    if (
        actor(session) is models.Actor.AGENT
        and step.actor is models.Actor.USER
        and confirmed != step.token
    ):
        raise StepConfirmationNeededError(step)

    expected, target = ("after", "before") if undo else ("before", "after")
    rows = list(reversed(change.rows)) if undo else change.rows
    tables = models.Base.metadata.tables
    current = [
        _read(session, tables[str(row["table"])], _key(tables, row)) for row in rows
    ]
    if any(
        not _matches(now, row[expected]) for now, row in zip(current, rows, strict=True)
    ):
        raise HistoryMismatchError(step)
    for row in rows:
        if row["table"] == "branch" and row[target] is None:
            branch_id = typing.cast("int", _key(tables, row)["id"])
            has_threads = session.scalar(
                sqlalchemy.select(models.Thread.id)
                .where(models.Thread.branch_id == branch_id)
                .limit(1)
            )
            if has_threads is not None:
                raise BranchHasThreadsError(step, branch_id)
            has_work = session.scalar(
                sqlalchemy.select(models.WorkSpan.id)
                .where(models.WorkSpan.branch_id == branch_id)
                .limit(1)
            )
            if has_work is not None:
                raise BranchHasWorkError(step, branch_id)

    connection = session.connection()
    # A row may point at one restored later in the same step.
    connection.exec_driver_sql("PRAGMA defer_foreign_keys=ON")
    for now, row in zip(current, rows, strict=True):
        table = tables[str(row["table"])]
        key = _key(tables, row)
        where = sqlalchemy.and_(
            *(table.c[name] == value for name, value in key.items())
        )
        image = row[target]
        if image is None:
            connection.execute(sqlalchemy.delete(table).where(where))
        elif now is None:
            connection.execute(
                sqlalchemy.insert(table).values(_decode(table, _image(image)))
            )
        else:
            connection.execute(
                sqlalchemy.update(table)
                .where(where)
                .values(_decode(table, _image(image)))
            )
    change.undone = undo
    session.commit()
    return step


def _matches(now: Image | None, recorded: object) -> bool:
    """Whether the row is as the entry recorded it.

    Only the columns the recorded image has count: entries recorded before a migration
    added a column have no value for it.
    """
    if now is None or recorded is None:
        return now is recorded
    return {name: now[name] for name in _image(recorded)} == recorded


def _image(value: object) -> Image:
    assert isinstance(value, dict)
    return typing.cast(Image, value)


def _key(
    tables: collections.abc.Mapping[str, sqlalchemy.Table], row: Image
) -> dict[str, object]:
    return _decode(tables[str(row["table"])], _image(row["key"]))
