import pathlib
import typing

import pytest
import sqlalchemy
import sqlalchemy.orm
from conftest import make_project

from saikei import core, db, models, notes, ownership, proposals

S = "session-s"


@pytest.fixture
def engine(tmp_path: pathlib.Path) -> sqlalchemy.Engine:
    """Root #1; owned #2 (session S) with #4 (and #6 under it) and #5; outside #3.

    Rank order, top first: 6, 4, 5, 2, 3, 1.
    """
    path = make_project(
        tmp_path, (1, "Owned"), (1, "Outside"), (2, "A"), (2, "B"), (4, "C")
    )
    engine = db.open_database(path)
    with engine.begin() as connection:
        connection.execute(
            sqlalchemy.update(models.Branch)
            .where(models.Branch.id == 2)
            .values(owned=True, session_id=S)
        )
    return engine


def _scope(engine: sqlalchemy.Engine, session_id: str) -> frozenset[int]:
    with sqlalchemy.orm.Session(engine) as session:
        return ownership.scope(session, session_id)


def _branch(engine: sqlalchemy.Engine, branch_id: int) -> models.Branch:
    with sqlalchemy.orm.Session(engine) as session:
        branch = session.get(models.Branch, branch_id)
        assert branch is not None
        return branch


def _draft_size(engine: sqlalchemy.Engine) -> int | None:
    with sqlalchemy.orm.Session(engine) as session:
        draft = session.scalars(
            sqlalchemy.select(models.Proposal).where(
                models.Proposal.status == models.ProposalStatus.DRAFT
            )
        ).one_or_none()
        return None if draft is None else len(draft.operations)


def _owned(
    engine: sqlalchemy.Engine, operation: str, session_id: str = S, **arguments: object
) -> proposals.Drafted | proposals.Applied | None:
    return proposals.draft_if_needed(
        engine, proposals.Step(operation, arguments), session_id
    )


def test_scope_of_owning_session(engine: sqlalchemy.Engine) -> None:
    assert _scope(engine, S) == {2, 4, 5, 6}
    assert _scope(engine, "other") == frozenset()


def test_scope_empty_when_not_owned(engine: sqlalchemy.Engine) -> None:
    with engine.begin() as connection:
        connection.execute(
            sqlalchemy.update(models.Branch)
            .where(models.Branch.id == 2)
            .values(owned=False)
        )

    assert _scope(engine, S) == frozenset()


def test_scope_leaves_out_pruned(engine: sqlalchemy.Engine) -> None:
    prune = core.PruneConfirmationNeededError
    try:
        core.prune_branch(engine, 4)
    except prune as needed:
        core.prune_branch(engine, 4, confirmed=needed.prune.token)

    assert _scope(engine, S) == {2, 5}


def test_owned_create_applies(engine: sqlalchemy.Engine) -> None:
    result = _owned(engine, "create_branch", parent_id=4, title="New", goal="")

    assert result == proposals.Applied("7")
    assert _branch(engine, 7).parent_id == 4
    assert _draft_size(engine) is None
    entry = core.undo(engine)
    assert (entry.label, entry.actor) == ('add "New" under #4', models.Actor.AGENT)


def test_owned_prune_takes_token(engine: sqlalchemy.Engine) -> None:
    result = _owned(engine, "prune_branch", branch_id=4)

    assert isinstance(result, proposals.Applied)
    assert _branch(engine, 4).pruned_at is not None
    assert _draft_size(engine) is None


def test_owned_prune_of_root_asks(engine: sqlalchemy.Engine) -> None:
    result = _owned(engine, "prune_branch", branch_id=2)

    assert isinstance(result, proposals.Drafted)
    assert _branch(engine, 2).pruned_at is None


def test_owned_title_of_root_asks(engine: sqlalchemy.Engine) -> None:
    result = _owned(engine, "edit_title", branch_id=2, title="X")

    assert isinstance(result, proposals.Drafted)
    assert _branch(engine, 2).title == "Owned"


def test_owned_title_of_descendant_applies(engine: sqlalchemy.Engine) -> None:
    result = _owned(engine, "edit_title", branch_id=6, title="X")

    assert result == proposals.Applied("")
    assert _branch(engine, 6).title == "X"


def test_owned_details_of_root_applies(engine: sqlalchemy.Engine) -> None:
    result = _owned(engine, "edit_details", branch_id=2, details="new", append=False)

    assert result == proposals.Applied("")
    assert _branch(engine, 2).details == "new"


def test_owned_todo_of_descendant_applies(engine: sqlalchemy.Engine) -> None:
    core.set_status(engine, 4, models.Status.DOING)

    result = _owned(engine, "set_status", branch_id=4, status="todo")

    assert result == proposals.Applied("")
    assert _branch(engine, 4).status is models.Status.TODO


def test_owned_move_past_outside_asks(engine: sqlalchemy.Engine) -> None:
    result = _owned(
        engine,
        "move_branch",
        branch_id=5,
        placement="below",
        target_id=3,
        with_descendants=False,
    )

    assert isinstance(result, proposals.Drafted)
    assert _branch(engine, 5).rank < _branch(engine, 3).rank


def test_owned_sort_inside_applies(engine: sqlalchemy.Engine) -> None:
    result = _owned(
        engine,
        "move_branch",
        branch_id=5,
        placement="above",
        target_id=4,
        with_descendants=False,
    )

    assert isinstance(result, proposals.Applied)
    assert _branch(engine, 5).rank < _branch(engine, 4).rank


def test_owned_reparent_out_of_scope_asks(engine: sqlalchemy.Engine) -> None:
    result = _owned(
        engine, "reparent_branch", branch_id=5, parent_id=3, with_descendants=False
    )

    assert isinstance(result, proposals.Drafted)
    assert _branch(engine, 5).parent_id == 2


def test_owned_applies_while_pending(engine: sqlalchemy.Engine) -> None:
    proposals.draft_if_needed(
        engine, proposals.Step("edit_title", {"branch_id": 3, "title": "Y"})
    )
    proposal_id = proposals.commit(engine)

    result = _owned(engine, "create_branch", parent_id=4, title="New", goal="")

    assert isinstance(result, proposals.Applied)
    assert proposals.accept(engine, proposal_id) is models.ProposalStatus.STALE


def test_owned_applies_while_draft_open(engine: sqlalchemy.Engine) -> None:
    proposals.draft_if_needed(
        engine, proposals.Step("edit_title", {"branch_id": 3, "title": "Y"})
    )

    result = _owned(engine, "edit_title", branch_id=6, title="X")

    assert result == proposals.Applied("")
    assert _draft_size(engine) == 1


def test_other_session_asks(engine: sqlalchemy.Engine) -> None:
    result = _owned(
        engine, "create_branch", session_id="other", parent_id=4, title="N", goal=""
    )

    assert isinstance(result, proposals.Drafted)


def test_owned_invalid_change_raises(engine: sqlalchemy.Engine) -> None:
    with pytest.raises(core.EmptyTitleError):
        _owned(engine, "edit_title", branch_id=6, title="")


@pytest.fixture
def user(engine: sqlalchemy.Engine) -> sqlalchemy.Engine:
    url = engine.url.database
    assert url is not None
    return db.open_database(pathlib.Path(url), actor=models.Actor.USER)


def _unown(engine: sqlalchemy.Engine) -> None:
    with engine.begin() as connection:
        connection.execute(
            sqlalchemy.update(models.Branch)
            .where(models.Branch.id == 2)
            .values(owned=False)
        )


def test_set_owned_replaces_descendant_sessions(
    engine: sqlalchemy.Engine, user: sqlalchemy.Engine
) -> None:
    _unown(engine)
    core.link_session(engine, 6, "T")

    core.set_owned(user, 2, True)

    assert _branch(engine, 2).owned
    assert _branch(engine, 2).session_id == S
    assert _branch(engine, 6).session_id is None
    step = core.undo(user)
    assert step.label == "owned #2"
    assert not _branch(engine, 2).owned
    assert _branch(engine, 6).session_id == "T"


def test_clear_owned_keeps_sessions(
    engine: sqlalchemy.Engine, user: sqlalchemy.Engine
) -> None:
    core.set_owned(user, 2, False)

    assert not _branch(engine, 2).owned
    assert _branch(engine, 2).session_id == S
    assert core.undo(user).label == "not owned #2"


def test_set_owned_refuses_pruned(
    engine: sqlalchemy.Engine, user: sqlalchemy.Engine
) -> None:
    _owned(engine, "prune_branch", branch_id=4)

    with pytest.raises(core.BranchPrunedError):
        core.set_owned(user, 4, True)


def test_note_tells_replaced_session(
    engine: sqlalchemy.Engine, user: sqlalchemy.Engine
) -> None:
    _unown(engine)
    core.link_session(engine, 6, "T")
    assert notes.note(engine, "T") is None

    core.set_owned(user, 2, True)

    assert notes.note(engine, "T") == (
        "#6 now belongs to the session of #2; stop work on it."
    )
    assert notes.note(engine, "T") is None


def test_owned_in_details(engine: sqlalchemy.Engine) -> None:
    assert (core.get_branch(engine, 2).owned, core.get_branch(engine, 2).owned_by) == (
        True,
        None,
    )
    assert core.get_branch(engine, 6).owned_by == 2
    assert core.get_branch(engine, 3).owned_by is None


DOING = models.Status.DOING
DONE = models.Status.DONE
TODO = models.Status.TODO


@pytest.fixture
def working(engine: sqlalchemy.Engine) -> sqlalchemy.Engine:
    """``engine`` with the root #1 and the owned #2 doing."""
    with engine.begin() as connection:
        connection.execute(
            sqlalchemy.update(models.Branch)
            .where(models.Branch.id.in_([1, 2]))
            .values(status=DOING)
        )
    return engine


def _current(
    engine: sqlalchemy.Engine, session_id: str = S, agent_id: str | None = None
) -> int | None:
    with sqlalchemy.orm.Session(engine) as session:
        return ownership.current(session, session_id, agent_id)


def test_current_starts_at_owned_branch(working: sqlalchemy.Engine) -> None:
    assert _current(working) == 2
    assert _current(working, "T") is None


def test_doing_descendant_does_not_claim(working: sqlalchemy.Engine) -> None:
    core.set_status(working, 4, DOING, session_id=S)

    assert _branch(working, 4).status is DOING
    assert _branch(working, 4).session_id is None
    assert _branch(working, 2).session_id == S
    assert _current(working) == 4


def test_doing_grandchild_promotes(working: sqlalchemy.Engine) -> None:
    core.set_status(working, 6, DOING, session_id=S)

    assert (_branch(working, 4).status, _branch(working, 6).status) == (DOING, DOING)
    assert _current(working) == 6


def test_second_path_refused(working: sqlalchemy.Engine) -> None:
    core.set_status(working, 4, DOING, session_id=S)

    with pytest.raises(ownership.PathConflictError) as raised:
        core.set_status(working, 5, DOING, session_id=S, confirmed="x")

    assert str(raised.value) == "one doing path: set #4 done or todo first"
    assert _branch(working, 5).status is TODO
    assert _current(working) == 4


def test_doing_ancestor_keeps_current(working: sqlalchemy.Engine) -> None:
    core.set_status(working, 6, DOING, session_id=S)

    change = core.set_status(working, 4, DOING, session_id=S)

    assert change.moved == change.promoted == ()
    assert _current(working) == 6


def test_done_moves_current_up(working: sqlalchemy.Engine) -> None:
    core.set_status(working, 6, DOING, session_id=S)

    core.set_status(working, 6, DONE)

    assert _current(working) == 4
    with pytest.raises(ownership.PathConflictError):
        core.set_status(working, 5, DOING, session_id=S, confirmed="x")


def test_undo_falls_back(working: sqlalchemy.Engine) -> None:
    core.set_status(working, 4, DOING, session_id=S)

    core.undo(working)

    assert _branch(working, 4).status is TODO
    assert _current(working) == 2


def test_other_session_cannot_claim_descendant(working: sqlalchemy.Engine) -> None:
    with pytest.raises(core.BranchClaimedError):
        core.set_status(working, 4, DOING, session_id="T")

    assert _branch(working, 4).status is TODO


def test_owned_doing_with_moves_applies(working: sqlalchemy.Engine) -> None:
    step = proposals.Step(
        "set_status", {"branch_id": 5, "status": "doing", "session_id": S}
    )

    result = proposals.draft_if_needed(working, step, S)

    assert isinstance(result, proposals.Applied)
    assert _draft_size(working) is None
    assert _branch(working, 5).status is DOING
    assert _current(working) == 5


def test_pruned_current_falls_back_to_doing_ancestor(
    working: sqlalchemy.Engine,
) -> None:
    core.set_status(working, 6, DOING, session_id=S)

    _owned(working, "prune_branch", branch_id=6)

    assert _current(working) == 4


def test_doing_already_doing_descendant_takes_path(
    working: sqlalchemy.Engine, user: sqlalchemy.Engine
) -> None:
    core.set_status(user, 4, DOING)

    core.set_status(working, 4, DOING, session_id=S)

    assert _current(working) == 4


def _agent_scope(engine: sqlalchemy.Engine, agent_id: str) -> frozenset[int]:
    with sqlalchemy.orm.Session(engine) as session:
        return ownership.scope(session, S, agent_id)


def _claims(engine: sqlalchemy.Engine) -> list[tuple[str, int, bool]]:
    with sqlalchemy.orm.Session(engine) as session:
        return [
            (claim.agent_id, claim.branch_id, claim.ended_at is None)
            for claim in session.scalars(
                sqlalchemy.select(models.AgentClaim).order_by(models.AgentClaim.id)
            )
        ]


def _doing(
    engine: sqlalchemy.Engine,
    branch_id: int,
    session_id: str = S,
    agent_id: str | None = None,
) -> None:
    try:
        core.set_status(
            engine,
            branch_id,
            models.Status.DOING,
            session_id=session_id,
            agent_id=agent_id,
        )
    except core.ConfirmationNeededError as needed:
        core.set_status(
            engine,
            branch_id,
            models.Status.DOING,
            session_id=session_id,
            agent_id=agent_id,
            confirmed=needed.change.token,
        )


def _end_agent(engine: sqlalchemy.Engine, agent_id: str) -> None:
    with db.locked_session(engine) as session:
        ownership.end_agent(session, S, agent_id)
        session.commit()


def test_agent_claims_subtree(engine: sqlalchemy.Engine) -> None:
    _doing(engine, 4, agent_id="a")

    assert _claims(engine) == [("a", 4, True)]
    assert _scope(engine, S) == {2, 5}
    assert _agent_scope(engine, "a") == {4, 6}
    assert _current(engine, S, "a") == 4
    assert _branch(engine, 4).session_id is None
    assert _branch(engine, 4).status is models.Status.DOING


def test_main_thread_refused_inside_claim(engine: sqlalchemy.Engine) -> None:
    _doing(engine, 4, agent_id="a")

    with pytest.raises(ownership.HeldByAgentError) as raised:
        _doing(engine, 6)

    assert str(raised.value) == "#6 is held by subagent a until it stops"
    assert _branch(engine, 6).status is models.Status.TODO


def test_second_agent_refused_inside_claim(engine: sqlalchemy.Engine) -> None:
    _doing(engine, 4, agent_id="a")

    with pytest.raises(ownership.HeldByAgentError):
        _doing(engine, 6, agent_id="b")
    _doing(engine, 5, agent_id="b")

    assert _claims(engine) == [("a", 4, True), ("b", 5, True)]


def test_agent_second_claim_conflicts(engine: sqlalchemy.Engine) -> None:
    _doing(engine, 4, agent_id="a")

    with pytest.raises(ownership.PathConflictError):
        _doing(engine, 5, agent_id="a")

    assert _branch(engine, 5).status is models.Status.TODO


def test_agent_goes_deeper_in_its_claim(engine: sqlalchemy.Engine) -> None:
    _doing(engine, 4, agent_id="a")
    _doing(engine, 6, agent_id="a")

    assert _current(engine, S, "a") == 6
    assert _claims(engine) == [("a", 4, True)]


def test_main_current_stays_above_claim(engine: sqlalchemy.Engine) -> None:
    _doing(engine, 4)
    _doing(engine, 6, agent_id="a")

    assert _claims(engine) == [("a", 6, True)]
    assert _current(engine, S) == 4


def test_main_current_falls_back_when_claimed(engine: sqlalchemy.Engine) -> None:
    _doing(engine, 4)
    _doing(engine, 4, agent_id="a")

    assert _current(engine, S) == 2


def test_end_agent_returns_subtree(engine: sqlalchemy.Engine) -> None:
    _doing(engine, 4, agent_id="a")

    _end_agent(engine, "a")
    _end_agent(engine, "a")

    assert _scope(engine, S) == {2, 4, 5, 6}
    assert _agent_scope(engine, "a") == frozenset()
    assert _current(engine, S, "a") is None
    assert _claims(engine) == [("a", 4, False)]


def test_end_agent_without_claim_changes_nothing(engine: sqlalchemy.Engine) -> None:
    _end_agent(engine, "a")

    assert _claims(engine) == []


def test_agent_without_owned_branch_claims_session(engine: sqlalchemy.Engine) -> None:
    _doing(engine, 3, session_id="t", agent_id="a")

    assert _claims(engine) == []
    assert _branch(engine, 3).session_id == "t"


def test_agent_cannot_take_owned_branch(engine: sqlalchemy.Engine) -> None:
    with pytest.raises(ownership.OwnedBranchClaimError):
        _doing(engine, 2, agent_id="a")

    assert _claims(engine) == []
    assert _branch(engine, 2).status is models.Status.TODO


def _as_agent(
    engine: sqlalchemy.Engine, operation: str, agent_id: str | None, **arguments: object
) -> proposals.Drafted | proposals.Applied | None:
    return proposals.draft_if_needed(
        engine, proposals.Step(operation, arguments), S, agent_id
    )


def test_agent_create_inside_claim_applies(engine: sqlalchemy.Engine) -> None:
    _doing(engine, 4, agent_id="a")

    result = _as_agent(engine, "create_branch", "a", parent_id=6, title="New")

    assert isinstance(result, proposals.Applied)
    assert _branch(engine, int(result.output)).parent_id == 6
    assert _draft_size(engine) is None


def test_agent_create_outside_claim_asks(engine: sqlalchemy.Engine) -> None:
    _doing(engine, 4, agent_id="a")

    result = _as_agent(engine, "create_branch", "a", parent_id=5, title="New")

    assert isinstance(result, proposals.Drafted)


def test_main_thread_inside_claim_asks(engine: sqlalchemy.Engine) -> None:
    _doing(engine, 4, agent_id="a")

    result = _as_agent(engine, "create_branch", None, parent_id=6, title="New")

    assert isinstance(result, proposals.Drafted)


def test_clear_owned_ends_claims(engine: sqlalchemy.Engine) -> None:
    _doing(engine, 4, agent_id="a")

    core.set_owned(engine, 2, False)

    assert _claims(engine) == [("a", 4, False)]


def _held(engine: sqlalchemy.Engine, branch_id: int) -> tuple[str, str] | None:
    with sqlalchemy.orm.Session(engine) as session:
        return ownership.held_by(session, branch_id)


def _confirm(
    engine: sqlalchemy.Engine, call: typing.Callable[..., object], *arguments: object
) -> None:
    try:
        call(engine, *arguments)
    except (
        core.PruneConfirmationNeededError,
        core.ReparentConfirmationNeededError,
    ) as needed:
        token = (
            needed.prune.token
            if isinstance(needed, core.PruneConfirmationNeededError)
            else needed.reparent.token
        )
        call(engine, *arguments, confirmed=token)


def test_agent_claim_applies_while_draft_open(working: sqlalchemy.Engine) -> None:
    _owned(working, "edit_title", branch_id=3, title="Renamed")

    arguments: dict[str, object] = {
        "branch_id": 4,
        "status": "doing",
        "session_id": S,
        "agent_id": "a",
    }
    result = proposals.draft_if_needed(
        working, proposals.Step("set_status", arguments), S, "a"
    )

    assert isinstance(result, proposals.Applied)
    assert _claims(working) == [("a", 4, True)]
    assert _draft_size(working) == 1


def test_drafted_agent_step_keeps_no_agent(engine: sqlalchemy.Engine) -> None:
    _owned(engine, "edit_title", branch_id=3, title="Renamed")

    result = proposals.draft_if_needed(
        engine,
        proposals.Step(
            "set_status",
            {"branch_id": 3, "status": "doing", "session_id": "t", "agent_id": "a"},
        ),
        "t",
        "a",
    )

    assert isinstance(result, proposals.Drafted)
    with sqlalchemy.orm.Session(engine) as session:
        draft = session.scalars(sqlalchemy.select(models.Proposal)).one()
        assert all(
            "agent_id" not in proposals.Step.from_json(op).arguments
            for op in draft.operations
        )


def test_agent_refused_above_live_claim(engine: sqlalchemy.Engine) -> None:
    _doing(engine, 6, agent_id="a")

    with pytest.raises(ownership.HeldByAgentError) as raised:
        _doing(engine, 4, agent_id="b")

    assert str(raised.value) == "#6 is held by subagent a until it stops"
    assert _claims(engine) == [("a", 6, True)]


def test_pruned_claim_is_dead(engine: sqlalchemy.Engine) -> None:
    _doing(engine, 4, agent_id="a")
    _confirm(engine, core.prune_branch, 4)

    assert _held(engine, 4) is None
    _doing(engine, 5, agent_id="a")
    assert _current(engine, S, "a") == 5


def test_claim_moved_out_of_owned_tree_is_dead(engine: sqlalchemy.Engine) -> None:
    _doing(engine, 4, agent_id="a")
    _confirm(engine, core.reparent_branch, 4, 3)

    assert _held(engine, 6) is None
    assert _scope(engine, S) == {2, 5}


def test_claim_dies_with_its_session_ownership(engine: sqlalchemy.Engine) -> None:
    _doing(engine, 4, agent_id="a")
    with engine.begin() as connection:
        connection.execute(
            sqlalchemy.update(models.Branch)
            .where(models.Branch.id == 2)
            .values(session_id="t")
        )

    assert _held(engine, 4) is None
    assert _scope(engine, "t") == {2, 4, 5, 6}


def test_undo_create_after_claim(engine: sqlalchemy.Engine) -> None:
    new = core.create_branch(engine, 5, "New")
    _doing(engine, new, agent_id="a")
    _end_agent(engine, "a")

    core.undo(engine)
    core.undo(engine)

    assert _scope(engine, S) == {2, 4, 5, 6}
    assert _current(engine, S) == 2


def _latest_path(engine: sqlalchemy.Engine, agent_id: str | None = None) -> int | None:
    holder = (
        models.PathChange.agent_id.is_(None)
        if agent_id is None
        else models.PathChange.agent_id == agent_id
    )
    with sqlalchemy.orm.Session(engine) as session:
        return session.scalars(
            sqlalchemy.select(models.PathChange.branch_id)
            .where(models.PathChange.session_id == S, holder)
            .order_by(models.PathChange.id.desc())
            .limit(1)
        ).first()


def _path_count(engine: sqlalchemy.Engine) -> int:
    with sqlalchemy.orm.Session(engine) as session:
        return session.scalars(
            sqlalchemy.select(sqlalchemy.func.count()).select_from(models.PathChange)
        ).one()


def test_done_records_path_change(working: sqlalchemy.Engine) -> None:
    _doing(working, 6)

    core.set_status(working, 6, DONE)

    assert _latest_path(working) == 4


def test_undo_records_path_change(working: sqlalchemy.Engine) -> None:
    _doing(working, 4)

    core.undo(working)

    assert _latest_path(working) == 2


def test_agent_done_records_path_change(working: sqlalchemy.Engine) -> None:
    _doing(working, 4, agent_id="a")
    _doing(working, 6, agent_id="a")

    core.set_status(working, 6, DONE)

    assert _latest_path(working, "a") == 4


def test_sync_writes_nothing_when_unchanged(working: sqlalchemy.Engine) -> None:
    _doing(working, 4)
    before = _path_count(working)

    core.edit_estimate(working, 3, models.Size.M)

    assert _path_count(working) == before


def test_redo_keeps_one_doing_path(working: sqlalchemy.Engine) -> None:
    _doing(working, 4)
    core.undo(working)
    core.redo(working)

    assert _current(working) == 4
    with pytest.raises(ownership.PathConflictError):
        _doing(working, 5)


def test_main_returns_to_deeper_branch_after_agent_stops(
    working: sqlalchemy.Engine,
) -> None:
    _doing(working, 4)
    _doing(working, 6)
    _doing(working, 4, agent_id="a")
    assert _current(working) == 2

    _end_agent(working, "a")
    core.edit_estimate(working, 3, models.Size.S)

    assert _current(working) == 6
