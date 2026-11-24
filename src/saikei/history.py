"""The undo history: every write session is recorded as one ``models.Change``.

``track`` hooks a session so that, at commit, the before and after images of every row it
inserted, updated or deleted are stored as one entry. Images are raw rows read from the
database, so effects the caller never looked at (rank renumbering, promotions) are in it,
and any mapped table is covered without code of its own.
"""

import dataclasses
import datetime
import enum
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
