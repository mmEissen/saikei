"""Database models."""

import datetime
import enum

import sqlalchemy
import sqlalchemy.orm


def utc_now() -> datetime.datetime:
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


class Size(enum.StrEnum):
    """A T-shirt size estimate: how long one engineer would take to complete a branch."""

    XS = "xs"
    S = "s"
    M = "m"
    L = "l"
    XL = "xl"

    @property
    def label(self) -> str:
        return self.value.upper()

    @property
    def fill(self) -> int:
        """How full the size's pie is drawn, in percent."""
        return _SIZE_FILLS[self]

    @property
    def time(self) -> str:
        return _SIZE_TIMES[self]


_SIZE_FILLS = {Size.XS: 0, Size.S: 25, Size.M: 50, Size.L: 75, Size.XL: 100}
_SIZE_TIMES = {
    Size.XS: "≪1h",
    Size.S: "~1h",
    Size.M: "~1 day",
    Size.L: "~1 week",
    Size.XL: "≫1 week",
}


class Document(enum.StrEnum):
    """A document the agent attaches to a branch for the user's approval."""

    DESIGN = "design"
    PLAN = "plan"


class DocumentState(enum.StrEnum):
    WAITING = "waiting"
    APPROVED = "approved"
    CHANGES = "changes"


class BuildMode(enum.StrEnum):
    """How the agent builds an approved plan: itself, or with a subagent per task."""

    INLINE = "inline"
    SUBAGENTS = "subagents"


class Actor(enum.StrEnum):
    """Who made a change: the human in the web UI or the agent through the CLI."""

    USER = "user"
    AGENT = "agent"


class Branch(Base):
    """A node in the project's tree. The branch without a parent is the trunk."""

    __tablename__ = "branch"
    # Ids are referenced outside the database (commits, notes): never hand out an id
    # again after undo deletes its branch.
    __table_args__ = (
        sqlalchemy.Index("ix_branch_session_id", "session_id", unique=True),
        {"sqlite_autoincrement": True},
    )

    id: sqlalchemy.orm.Mapped[int] = sqlalchemy.orm.mapped_column(primary_key=True)
    parent_id: sqlalchemy.orm.Mapped[int | None] = sqlalchemy.orm.mapped_column(
        sqlalchemy.ForeignKey("branch.id")
    )
    title: sqlalchemy.orm.Mapped[str]
    goal: sqlalchemy.orm.Mapped[str] = sqlalchemy.orm.mapped_column(default="")
    details: sqlalchemy.orm.Mapped[str] = sqlalchemy.orm.mapped_column(
        default="", server_default=""
    )
    """Markdown context that expands on the goal (design notes, links to documents)."""
    status: sqlalchemy.orm.Mapped[Status] = sqlalchemy.orm.mapped_column(
        sqlalchemy.Enum(Status, native_enum=False, values_callable=_enum_values),
        default=Status.TODO,
    )
    estimate: sqlalchemy.orm.Mapped[Size | None] = sqlalchemy.orm.mapped_column(
        sqlalchemy.Enum(Size, native_enum=False, values_callable=_enum_values)
    )
    rank: sqlalchemy.orm.Mapped[int]
    """Priority: lower is higher priority; visible branches have distinct ranks."""
    pruned_at: sqlalchemy.orm.Mapped[datetime.datetime | None]
    session_id: sqlalchemy.orm.Mapped[str | None]
    """The Claude Code session that claimed the branch by setting it doing; kept after done.
    A session claims at most one branch."""
    owned: sqlalchemy.orm.Mapped[bool] = sqlalchemy.orm.mapped_column(
        default=False, server_default=sqlalchemy.false()
    )
    """Set by the user in the web UI: the session of the branch changes the branch and its
    descendants without asking."""
    design_path: sqlalchemy.orm.Mapped[str | None]
    """Repo path of the attached design doc."""
    design_state: sqlalchemy.orm.Mapped[DocumentState | None] = (
        sqlalchemy.orm.mapped_column(
            sqlalchemy.Enum(
                DocumentState, native_enum=False, values_callable=_enum_values
            )
        )
    )
    plan_path: sqlalchemy.orm.Mapped[str | None]
    """Repo path of the attached plan."""
    plan_state: sqlalchemy.orm.Mapped[DocumentState | None] = (
        sqlalchemy.orm.mapped_column(
            sqlalchemy.Enum(
                DocumentState, native_enum=False, values_callable=_enum_values
            )
        )
    )
    plan_build: sqlalchemy.orm.Mapped[BuildMode | None] = sqlalchemy.orm.mapped_column(
        sqlalchemy.Enum(BuildMode, native_enum=False, values_callable=_enum_values)
    )
    """How the user chose to build the approved plan."""
    created_at: sqlalchemy.orm.Mapped[datetime.datetime] = sqlalchemy.orm.mapped_column(
        default=utc_now
    )
    updated_at: sqlalchemy.orm.Mapped[datetime.datetime] = sqlalchemy.orm.mapped_column(
        default=utc_now, onupdate=utc_now
    )


class Thread(Base):
    """A conversation between the user and the agent on a branch.

    Threads and their comments are written outside the undo history: undo never takes back
    what the other side may already have read.
    """

    __tablename__ = "thread"
    # Ids are printed to the agent, which refers to the thread by them later.
    __table_args__ = ({"sqlite_autoincrement": True},)

    id: sqlalchemy.orm.Mapped[int] = sqlalchemy.orm.mapped_column(primary_key=True)
    branch_id: sqlalchemy.orm.Mapped[int] = sqlalchemy.orm.mapped_column(
        sqlalchemy.ForeignKey("branch.id")
    )
    awaiting_pid: sqlalchemy.orm.Mapped[int | None]
    """The pid of a ``bonsai await`` waiting for the user's reply; stale if it was killed."""
    created_at: sqlalchemy.orm.Mapped[datetime.datetime] = sqlalchemy.orm.mapped_column(
        default=utc_now
    )


class Comment(Base):
    """One message in a thread, by the user or the agent. Never changed after writing."""

    __tablename__ = "comment"
    __table_args__ = ({"sqlite_autoincrement": True},)

    id: sqlalchemy.orm.Mapped[int] = sqlalchemy.orm.mapped_column(primary_key=True)
    thread_id: sqlalchemy.orm.Mapped[int] = sqlalchemy.orm.mapped_column(
        sqlalchemy.ForeignKey("thread.id")
    )
    author: sqlalchemy.orm.Mapped[Actor] = sqlalchemy.orm.mapped_column(
        sqlalchemy.Enum(Actor, native_enum=False, values_callable=_enum_values)
    )
    text: sqlalchemy.orm.Mapped[str]
    """Markdown."""
    created_at: sqlalchemy.orm.Mapped[datetime.datetime] = sqlalchemy.orm.mapped_column(
        default=utc_now
    )


class Change(Base):
    """One undo step: the rows one write session changed, before and after.

    ``rows`` holds ``{"table", "key", "before", "after"}`` dicts in capture order; ``key``,
    ``before`` and ``after`` map column names to JSON values, ``before`` is ``None`` for an
    inserted row and ``after`` for a deleted one.
    """

    __tablename__ = "change"
    # Confirmation tokens name an entry by id: an id handed out again would let a stale
    # token confirm a different change.
    __table_args__ = ({"sqlite_autoincrement": True},)

    id: sqlalchemy.orm.Mapped[int] = sqlalchemy.orm.mapped_column(primary_key=True)
    label: sqlalchemy.orm.Mapped[str]
    actor: sqlalchemy.orm.Mapped[Actor] = sqlalchemy.orm.mapped_column(
        sqlalchemy.Enum(Actor, native_enum=False, values_callable=_enum_values)
    )
    created_at: sqlalchemy.orm.Mapped[datetime.datetime] = sqlalchemy.orm.mapped_column(
        default=utc_now
    )
    undone: sqlalchemy.orm.Mapped[bool] = sqlalchemy.orm.mapped_column(default=False)
    rows: sqlalchemy.orm.Mapped[list[dict[str, object]]] = sqlalchemy.orm.mapped_column(
        sqlalchemy.JSON
    )


class WorkSpan(Base):
    """A stretch of one agent turn spent on a branch (the focus at that time).

    Written only by ``spans`` through Core statements, outside the undo history: undo never
    changes recorded time. ``ended_at`` is ``None`` while the turn runs. A running turn's
    spans count as measured so far (``measured_until``); its Stop confirms them, and a turn
    interrupted without one is confirmed at the next prompt, ending at its last measurement.
    """

    __tablename__ = "work_span"
    __table_args__ = (
        sqlalchemy.Index(
            "ix_work_span_agent", "session_id", "agent_id", "branch_id", unique=True
        ),
        {"sqlite_autoincrement": True},
    )

    id: sqlalchemy.orm.Mapped[int] = sqlalchemy.orm.mapped_column(primary_key=True)
    branch_id: sqlalchemy.orm.Mapped[int] = sqlalchemy.orm.mapped_column(
        sqlalchemy.ForeignKey("branch.id")
    )
    session_id: sqlalchemy.orm.Mapped[str]
    """The Claude Code session whose turn this is."""
    started_at: sqlalchemy.orm.Mapped[datetime.datetime] = sqlalchemy.orm.mapped_column(
        default=utc_now
    )
    ended_at: sqlalchemy.orm.Mapped[datetime.datetime | None]
    confirmed: sqlalchemy.orm.Mapped[bool] = sqlalchemy.orm.mapped_column(
        default=False, server_default=sqlalchemy.false()
    )
    input_tokens: sqlalchemy.orm.Mapped[int | None]
    """Tokens of the main session's messages in this span (see ``transcript.Usage``);
    ``None`` when not measured, e.g. spans recorded before token tracking."""
    cache_creation_tokens: sqlalchemy.orm.Mapped[int | None]
    cache_read_tokens: sqlalchemy.orm.Mapped[int | None]
    output_tokens: sqlalchemy.orm.Mapped[int | None]
    cost: sqlalchemy.orm.Mapped[float | None]
    """API-equivalent dollars of those messages at the prices when recorded (see
    ``prices``); ``None`` when not measured or a message's model has no price."""
    measured_until: sqlalchemy.orm.Mapped[datetime.datetime | None]
    """Until when the open span of a running turn is measured (``spans.progress``): its
    time counts up to here. ``None`` before the first measurement."""
    agent_id: sqlalchemy.orm.Mapped[str | None]
    """The subagent whose tokens this row holds; ``None`` for a turn span. An agent span has
    zero duration and is confirmed when recorded."""


class SessionCursor(Base):
    """The newest ``change`` and ``comment`` ids a Claude Code session has been told about.

    Written only by ``notes`` through Core statements, outside the undo history.
    """

    __tablename__ = "session_cursor"

    session_id: sqlalchemy.orm.Mapped[str] = sqlalchemy.orm.mapped_column(
        primary_key=True
    )
    change_id: sqlalchemy.orm.Mapped[int]
    comment_id: sqlalchemy.orm.Mapped[int]
    awaiting_pid: sqlalchemy.orm.Mapped[int | None]
    """The ``bonsai await-branch`` process waiting for the user's next decision or comment
    on the session's branch."""


class DocumentSeen(Base):
    """The states of a branch's design and plan that a Claude Code session last knew
    (``notes.document_seen``); empty: none attached.

    Written only by ``notes`` through Core statements, outside the undo history.
    """

    __tablename__ = "document_seen"

    session_id: sqlalchemy.orm.Mapped[str] = sqlalchemy.orm.mapped_column(
        primary_key=True
    )
    branch_id: sqlalchemy.orm.Mapped[int] = sqlalchemy.orm.mapped_column(
        sqlalchemy.ForeignKey("branch.id"), primary_key=True
    )
    design: sqlalchemy.orm.Mapped[str] = sqlalchemy.orm.mapped_column(default="")
    plan: sqlalchemy.orm.Mapped[str] = sqlalchemy.orm.mapped_column(default="")


class PathChange(Base):
    """A holder of an owned branch (a session's main thread, or one of its subagents)
    made ``branch_id`` its current branch (see ``ownership.current``).

    Written only by ``ownership`` through Core statements, outside the undo history.
    ``branch_id`` has no foreign key: undo may delete the branch.
    """

    __tablename__ = "path_change"
    __table_args__ = (
        sqlalchemy.Index("ix_path_change_holder", "session_id", "agent_id", "id"),
        {"sqlite_autoincrement": True},
    )

    id: sqlalchemy.orm.Mapped[int] = sqlalchemy.orm.mapped_column(primary_key=True)
    session_id: sqlalchemy.orm.Mapped[str]
    agent_id: sqlalchemy.orm.Mapped[str | None]
    """The subagent; ``None`` for the session's main thread."""
    branch_id: sqlalchemy.orm.Mapped[int]
    at: sqlalchemy.orm.Mapped[datetime.datetime] = sqlalchemy.orm.mapped_column(
        default=utc_now
    )
    taken: sqlalchemy.orm.Mapped[bool] = sqlalchemy.orm.mapped_column(
        default=True, server_default=sqlalchemy.true()
    )
    """Whether the holder set ``branch_id`` doing; ``False`` for a row
    ``ownership.sync_paths`` recorded after done, todo, prune, undo or redo. Only taken
    rows decide the current branch; all rows date the holder's tokens."""


class AgentClaim(Base):
    """A subagent of the session that owns a branch holds the sub-tree of ``branch_id``
    from ``started_at`` until it stops (``ended_at``; ``None`` while it runs).

    Written only by ``ownership`` through Core statements, outside the undo history.
    ``branch_id`` has no foreign key: undo may delete the branch.
    """

    __tablename__ = "agent_claim"
    __table_args__ = (
        sqlalchemy.Index("ix_agent_claim_holder", "session_id", "agent_id"),
        {"sqlite_autoincrement": True},
    )

    id: sqlalchemy.orm.Mapped[int] = sqlalchemy.orm.mapped_column(primary_key=True)
    session_id: sqlalchemy.orm.Mapped[str]
    agent_id: sqlalchemy.orm.Mapped[str]
    branch_id: sqlalchemy.orm.Mapped[int]
    started_at: sqlalchemy.orm.Mapped[datetime.datetime] = sqlalchemy.orm.mapped_column(
        default=utc_now
    )
    ended_at: sqlalchemy.orm.Mapped[datetime.datetime | None]


class ProposalStatus(enum.StrEnum):
    DRAFT = "draft"
    """Still being put together by the agent; not shown to the user."""
    PENDING = "pending"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    STALE = "stale"
    """The tree changed before the user accepted; nothing was applied."""
    WITHDRAWN = "withdrawn"
    """The command that waited for the answer stopped."""


class Proposal(Base):
    """A tree change the agent proposed; the user accepts or rejects it in the web UI.

    Written only by ``proposals`` through Core statements, outside the undo history: undo
    never takes back an answer the agent may already have read.
    """

    __tablename__ = "proposal"
    # Ids are printed to the agent and posted back by the UI.
    __table_args__ = ({"sqlite_autoincrement": True},)

    id: sqlalchemy.orm.Mapped[int] = sqlalchemy.orm.mapped_column(primary_key=True)
    operations: sqlalchemy.orm.Mapped[list[dict[str, object]]] = (
        sqlalchemy.orm.mapped_column(sqlalchemy.JSON)
    )
    """The changes in order: ``{"operation": a name in proposals.OPERATIONS,
    "arguments": its keyword arguments as JSON values}``."""
    summaries: sqlalchemy.orm.Mapped[list[str]] = sqlalchemy.orm.mapped_column(
        sqlalchemy.JSON
    )
    """One line per change, for the user."""
    fingerprint: sqlalchemy.orm.Mapped[str]
    """``proposals.fingerprint`` of the tree when proposed."""
    status: sqlalchemy.orm.Mapped[ProposalStatus] = sqlalchemy.orm.mapped_column(
        sqlalchemy.Enum(
            ProposalStatus, native_enum=False, values_callable=_enum_values
        ),
        default=ProposalStatus.PENDING,
    )
    reason: sqlalchemy.orm.Mapped[str] = sqlalchemy.orm.mapped_column(default="")
    """Why the user rejected it; may be empty."""
    waiting_pid: sqlalchemy.orm.Mapped[int | None]
    """The pid of the command waiting for the answer; stale if it was killed."""
    created_at: sqlalchemy.orm.Mapped[datetime.datetime] = sqlalchemy.orm.mapped_column(
        default=utc_now
    )
