import collections.abc
import os
import pathlib
import threading

import pytest
import sqlalchemy
import sqlalchemy.orm

from saikei import core, db, models, proposals


@pytest.fixture
def engine(database: pathlib.Path) -> sqlalchemy.Engine:
    return db.open_database(database)


@pytest.fixture
def user(database: pathlib.Path) -> sqlalchemy.Engine:
    return db.open_database(database, actor=models.Actor.USER)


def _branch(engine: sqlalchemy.Engine, branch_id: int) -> models.Branch:
    with sqlalchemy.orm.Session(engine) as session:
        branch = session.get(models.Branch, branch_id)
        assert branch is not None
        return branch


def _proposal(engine: sqlalchemy.Engine, proposal_id: int) -> models.Proposal:
    with sqlalchemy.orm.Session(engine) as session:
        proposal = session.get(models.Proposal, proposal_id)
        assert proposal is not None
        return proposal


def _proposal_count(engine: sqlalchemy.Engine) -> int:
    with sqlalchemy.orm.Session(engine) as session:
        return (
            session.scalar(
                sqlalchemy.select(sqlalchemy.func.count()).select_from(models.Proposal)
            )
            or 0
        )


def _rename(engine: sqlalchemy.Engine) -> int:
    return proposals.propose(
        engine, "edit_title", {"branch_id": 2, "title": "X"}
    ).proposal_id


def test_propose_changes_nothing(engine: sqlalchemy.Engine) -> None:
    proposal_id = _rename(engine)

    assert _branch(engine, 2).title == "A"
    proposal = _proposal(engine, proposal_id)
    assert proposal.status is models.ProposalStatus.PENDING
    assert proposal.summaries == ['Rename #2 to "X"']


def test_propose_invalid_raises_and_stores_nothing(engine: sqlalchemy.Engine) -> None:
    with pytest.raises(core.EmptyTitleError):
        proposals.propose(engine, "edit_title", {"branch_id": 2, "title": ""})

    assert _proposal_count(engine) == 0


def test_propose_unknown_operation_refused(engine: sqlalchemy.Engine) -> None:
    with pytest.raises(proposals.UnknownOperationError):
        proposals.propose(engine, "edit_estimate", {"branch_id": 2, "size": "xs"})


def test_accept_applies(engine: sqlalchemy.Engine, user: sqlalchemy.Engine) -> None:
    proposal_id = _rename(engine)

    status = proposals.accept(user, proposal_id)

    assert status is models.ProposalStatus.ACCEPTED
    assert _branch(engine, 2).title == "X"
    with sqlalchemy.orm.Session(engine) as session:
        latest = session.scalars(
            sqlalchemy.select(models.Change).order_by(models.Change.id.desc())
        ).first()
    assert latest is not None
    assert latest.actor is models.Actor.USER


def test_create_branch_output_is_new_id(
    engine: sqlalchemy.Engine, user: sqlalchemy.Engine
) -> None:
    proposed = proposals.propose(
        engine, "create_branch", {"parent_id": 1, "title": "New"}
    )

    proposals.accept(user, proposed.proposal_id)

    assert proposed.output == "5"
    assert _branch(engine, 5).title == "New"


def test_prune_round_trip(engine: sqlalchemy.Engine, user: sqlalchemy.Engine) -> None:
    with pytest.raises(core.PruneConfirmationNeededError) as needed:
        core.prune_branch(engine, 2)

    proposal_id = proposals.propose(
        engine, "prune_branch", {"branch_id": 2}
    ).proposal_id

    assert _proposal(engine, proposal_id).summaries == ["Prunes #2 and sub-branches #4"]
    assert needed.value.prune.summary == "prunes #2 and sub-branches #4"
    assert proposals.accept(user, proposal_id) is models.ProposalStatus.ACCEPTED
    assert _branch(engine, 2).pruned_at is not None


def test_stale_after_tree_change(
    engine: sqlalchemy.Engine, user: sqlalchemy.Engine
) -> None:
    proposal_id = _rename(engine)
    core.edit_goal(user, 3, "g")

    status = proposals.accept(user, proposal_id)

    assert status is models.ProposalStatus.STALE
    assert _proposal(engine, proposal_id).status is models.ProposalStatus.STALE
    assert _branch(engine, 2).title == "A"


def test_accept_twice_refused(
    engine: sqlalchemy.Engine, user: sqlalchemy.Engine
) -> None:
    proposal_id = _rename(engine)
    proposals.accept(user, proposal_id)

    with pytest.raises(proposals.NotPendingError):
        proposals.accept(user, proposal_id)

    assert _proposal(engine, proposal_id).status is models.ProposalStatus.ACCEPTED


def test_reject_stores_reason(
    engine: sqlalchemy.Engine, user: sqlalchemy.Engine
) -> None:
    proposal_id = _rename(engine)

    proposals.reject(user, proposal_id, "no")

    proposal = _proposal(engine, proposal_id)
    assert proposal.status is models.ProposalStatus.REJECTED
    assert proposal.reason == "no"
    with pytest.raises(proposals.NotPendingError):
        proposals.accept(user, proposal_id)


def _set_waiting_pid(engine: sqlalchemy.Engine, proposal_id: int, pid: int) -> None:
    with db.locked_session(engine) as session:
        session.connection().execute(
            sqlalchemy.update(models.Proposal)
            .where(models.Proposal.id == proposal_id)
            .values(waiting_pid=pid)
        )
        session.commit()


def test_pending_lists_live_proposals(engine: sqlalchemy.Engine) -> None:
    proposal_id = _rename(engine)

    assert [p.id for p in proposals.pending(engine)] == [proposal_id]


def test_dead_pid_not_pending(
    engine: sqlalchemy.Engine, user: sqlalchemy.Engine
) -> None:
    proposal_id = _rename(engine)
    _set_waiting_pid(engine, proposal_id, 2**22 + 12345)

    assert proposals.pending(engine) == []
    with pytest.raises(proposals.NotPendingError):
        proposals.accept(user, proposal_id)


def test_await_returns_after_accept(
    engine: sqlalchemy.Engine, user: sqlalchemy.Engine
) -> None:
    proposal_id = _rename(engine)

    answers: list[models.Proposal] = []
    thread = threading.Thread(
        target=lambda: answers.append(
            proposals.await_proposal(engine, proposal_id, poll_seconds=0.02)
        )
    )
    thread.start()
    proposals.accept(user, proposal_id)
    thread.join(timeout=5)

    (proposal,) = answers
    assert proposal.status is models.ProposalStatus.ACCEPTED


def test_await_returns_after_reject(
    engine: sqlalchemy.Engine, user: sqlalchemy.Engine
) -> None:
    proposal_id = _rename(engine)
    proposals.reject(user, proposal_id, "later")

    proposal = proposals.await_proposal(engine, proposal_id, poll_seconds=0.02)

    assert proposal.status is models.ProposalStatus.REJECTED
    assert proposal.reason == "later"


def test_withdrawn_on_exit(
    engine: sqlalchemy.Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    proposal_id = _rename(engine)

    def interrupted(*_args: object, **_kwargs: object) -> int:
        raise SystemExit(143)

    monkeypatch.setattr(db, "wait_for_commit", interrupted)
    with pytest.raises(SystemExit):
        proposals.await_proposal(engine, proposal_id, poll_seconds=0.02)

    assert _proposal(engine, proposal_id).status is models.ProposalStatus.WITHDRAWN


_Setup = collections.abc.Callable[[sqlalchemy.Engine], None]


def _prune_b(engine: sqlalchemy.Engine) -> None:
    with pytest.raises(core.PruneConfirmationNeededError) as needed:
        core.prune_branch(engine, 3)
    core.prune_branch(engine, 3, confirmed=needed.value.prune.token)


def _c_doing(engine: sqlalchemy.Engine) -> None:
    try:
        core.set_status(engine, 4, models.Status.DOING)
    except core.ConfirmationNeededError as needed:
        core.set_status(engine, 4, models.Status.DOING, confirmed=needed.change.token)


def _nothing(_engine: sqlalchemy.Engine) -> None:
    pass


_CASES: dict[str, tuple[_Setup, dict[str, object]]] = {
    "create_branch": (_nothing, {"parent_id": 1, "title": "N"}),
    "move_branch": (_nothing, {"branch_id": 3, "placement": "above", "target_id": 2}),
    "reparent_branch": (_nothing, {"branch_id": 3, "parent_id": 2}),
    "prune_branch": (_nothing, {"branch_id": 3}),
    "restore_branch": (_prune_b, {"branch_id": 3, "parent_id": 1}),
    "set_status": (_c_doing, {"branch_id": 4, "status": "todo"}),
    "edit_title": (_nothing, {"branch_id": 2, "title": "X"}),
    "edit_goal": (_nothing, {"branch_id": 2, "goal": "g"}),
    "edit_details": (_nothing, {"branch_id": 2, "details": "d"}),
}


def test_cases_cover_every_operation() -> None:
    assert set(_CASES) == set(proposals.OPERATIONS)


@pytest.mark.parametrize("operation", sorted(_CASES))
def test_every_operation_round_trips(
    operation: str, engine: sqlalchemy.Engine, user: sqlalchemy.Engine
) -> None:
    setup, arguments = _CASES[operation]
    setup(engine)

    proposal_id = proposals.propose(engine, operation, arguments).proposal_id

    assert proposals.accept(user, proposal_id) is models.ProposalStatus.ACCEPTED


def test_second_proposal_refused_while_one_waits(engine: sqlalchemy.Engine) -> None:
    first = _rename(engine)

    with pytest.raises(proposals.ProposalWaitingError) as refused:
        proposals.propose(engine, "edit_goal", {"branch_id": 3, "goal": "g"})

    assert f"#{first}" in str(refused.value)
    assert _proposal_count(engine) == 1


def test_proposal_allowed_after_answer(
    engine: sqlalchemy.Engine, user: sqlalchemy.Engine
) -> None:
    proposals.reject(user, _rename(engine), "")

    proposals.propose(engine, "edit_goal", {"branch_id": 3, "goal": "g"})

    assert _proposal_count(engine) == 2


def test_proposal_allowed_when_waiting_command_died(engine: sqlalchemy.Engine) -> None:
    _set_waiting_pid(engine, _rename(engine), 2**22 + 12345)

    proposals.propose(engine, "edit_goal", {"branch_id": 3, "goal": "g"})

    assert _proposal_count(engine) == 2


def _insert_pending(engine: sqlalchemy.Engine, *steps: proposals.Step) -> int:
    with db.batch(engine, None) as session:
        result = session.connection().execute(
            sqlalchemy.insert(models.Proposal).values(
                operations=[step.as_json() for step in steps],
                summaries=["s"] * len(steps),
                fingerprint=proposals.fingerprint(session),
                status=models.ProposalStatus.PENDING,
                reason="",
                waiting_pid=os.getpid(),
                created_at=models.utc_now(),
            )
        )
        session.commit()
    (proposal_id,) = result.inserted_primary_key or (None,)
    assert isinstance(proposal_id, int)
    return proposal_id


def _change_count(engine: sqlalchemy.Engine) -> int:
    with sqlalchemy.orm.Session(engine) as session:
        return (
            session.scalar(
                sqlalchemy.select(sqlalchemy.func.count()).select_from(models.Change)
            )
            or 0
        )


def test_accept_all_or_nothing(
    engine: sqlalchemy.Engine, user: sqlalchemy.Engine
) -> None:
    proposal_id = _insert_pending(
        engine,
        proposals.Step("edit_title", {"branch_id": 2, "title": "X"}),
        proposals.Step("edit_title", {"branch_id": 99, "title": "Y"}),
        proposals.Step("edit_goal", {"branch_id": 3, "goal": "g"}),
    )
    changes = _change_count(engine)

    assert proposals.accept(user, proposal_id) is models.ProposalStatus.STALE

    assert _branch(engine, 2).title == "A"
    assert _branch(engine, 3).goal == ""
    assert _change_count(engine) == changes


def test_accept_is_one_undo_step(
    engine: sqlalchemy.Engine, user: sqlalchemy.Engine
) -> None:
    proposal_id = _insert_pending(
        engine,
        proposals.Step("edit_title", {"branch_id": 2, "title": "X"}),
        proposals.Step("edit_goal", {"branch_id": 3, "goal": "g"}),
    )
    changes = _change_count(engine)

    assert proposals.accept(user, proposal_id) is models.ProposalStatus.ACCEPTED

    assert (_branch(engine, 2).title, _branch(engine, 3).goal) == ("X", "g")
    assert _change_count(engine) == changes + 1
    with sqlalchemy.orm.Session(engine) as session:
        latest = session.scalars(
            sqlalchemy.select(models.Change).order_by(models.Change.id.desc())
        ).first()
    assert latest is not None
    assert latest.label == f"proposal #{proposal_id}"
