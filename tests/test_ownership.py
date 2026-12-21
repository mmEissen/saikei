import pathlib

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


def _current(engine: sqlalchemy.Engine, session_id: str = S) -> int | None:
    with sqlalchemy.orm.Session(engine) as session:
        return ownership.current(session, session_id)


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
