"""Database models."""

import datetime
import enum

import sqlalchemy
import sqlalchemy.orm


def _utc_now() -> datetime.datetime:
    # Naive UTC: SQLite drops time zones, so aware values would not round-trip.
    return datetime.datetime.now(datetime.UTC).replace(tzinfo=None)


def _enum_values(enum_type: type[enum.Enum]) -> list[str]:
    # Store the lowercase values ("todo"), not the member names ("TODO").
    return [str(member.value) for member in enum_type]


class Base(sqlalchemy.orm.DeclarativeBase):
    pass


class Status(enum.StrEnum):
    TODO = "todo"
    DOING = "doing"
    DONE = "done"


class Goal(Base):
    """A node in the project's goal tree. The goal without a parent is the project's root goal."""

    __tablename__ = "goal"

    id: sqlalchemy.orm.Mapped[int] = sqlalchemy.orm.mapped_column(primary_key=True)
    parent_id: sqlalchemy.orm.Mapped[int | None] = sqlalchemy.orm.mapped_column(
        sqlalchemy.ForeignKey("goal.id")
    )
    title: sqlalchemy.orm.Mapped[str]
    description: sqlalchemy.orm.Mapped[str] = sqlalchemy.orm.mapped_column(default="")
    status: sqlalchemy.orm.Mapped[Status] = sqlalchemy.orm.mapped_column(
        sqlalchemy.Enum(Status, native_enum=False, values_callable=_enum_values),
        default=Status.TODO,
    )
    rank: sqlalchemy.orm.Mapped[int]
    """Priority: lower is higher priority, equal ranks are tied."""
    pruned_at: sqlalchemy.orm.Mapped[datetime.datetime | None]
    created_at: sqlalchemy.orm.Mapped[datetime.datetime] = sqlalchemy.orm.mapped_column(
        default=_utc_now
    )
    updated_at: sqlalchemy.orm.Mapped[datetime.datetime] = sqlalchemy.orm.mapped_column(
        default=_utc_now, onupdate=_utc_now
    )
