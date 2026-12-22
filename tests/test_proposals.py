import collections.abc
import os
import pathlib
import threading

import pytest
import sqlalchemy
import sqlalchemy.orm

from saikei import core, db, layout, models, proposals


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


def _propose(
    engine: sqlalchemy.Engine, operation: str, arguments: dict[str, object]
) -> proposals.Drafted:
    """Draft the change on its own and commit it: a pending proposal of one change."""
    step = proposals.Step(operation, dict(arguments))
    if not proposals.asks_first(step):
        # Free changes join only an open draft: open one with a change that is a no-op.
        proposals.draft_if_needed(
            engine, proposals.Step("edit_goal", {"branch_id": 1, "goal": ""})
        )
    drafted = proposals.draft_if_needed(engine, step)
    assert isinstance(drafted, proposals.Drafted)
    proposals.commit(engine)
    return drafted


def _rename(engine: sqlalchemy.Engine) -> int:
    return _propose(engine, "edit_title", {"branch_id": 2, "title": "X"}).proposal_id


def test_propose_changes_nothing(engine: sqlalchemy.Engine) -> None:
    proposal_id = _rename(engine)

    assert _branch(engine, 2).title == "A"
    proposal = _proposal(engine, proposal_id)
    assert proposal.status is models.ProposalStatus.PENDING
    assert proposal.summaries == ['Rename #2 to "X"']


def test_propose_invalid_raises_and_stores_nothing(engine: sqlalchemy.Engine) -> None:
    with pytest.raises(core.EmptyTitleError):
        _propose(engine, "edit_title", {"branch_id": 2, "title": ""})

    assert _proposal_count(engine) == 0


def test_propose_unknown_operation_refused(engine: sqlalchemy.Engine) -> None:
    with pytest.raises(proposals.UnknownOperationError):
        _propose(engine, "undo", {})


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
    proposed = _propose(engine, "create_branch", {"parent_id": 1, "title": "New"})

    proposals.accept(user, proposed.proposal_id)

    assert proposed.output == "5"
    assert _branch(engine, 5).title == "New"


def test_prune_round_trip(engine: sqlalchemy.Engine, user: sqlalchemy.Engine) -> None:
    with pytest.raises(core.PruneConfirmationNeededError) as needed:
        core.prune_branch(engine, 2)

    proposal_id = _propose(engine, "prune_branch", {"branch_id": 2}).proposal_id

    assert _proposal(engine, proposal_id).summaries == ["Prunes #2 and sub-branches #4"]
    assert needed.value.change.summary == "prunes #2 and sub-branches #4"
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


def test_drafted_status_stale_after_tree_change(
    engine: sqlalchemy.Engine, user: sqlalchemy.Engine
) -> None:
    proposals.draft_if_needed(
        engine, proposals.Step("set_status", {"branch_id": 3, "status": "doing"})
    )
    proposal_id = proposals.commit(engine)
    core.set_status(user, 4, models.Status.DOING)

    assert proposals.accept(user, proposal_id) is models.ProposalStatus.STALE
    assert _branch(engine, 3).status is models.Status.TODO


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


def test_back_to_draft_on_exit(
    engine: sqlalchemy.Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    proposal_id = _rename(engine)

    def interrupted(*_args: object, **_kwargs: object) -> int:
        raise SystemExit(143)

    monkeypatch.setattr(db, "wait_for_commit", interrupted)
    with pytest.raises(SystemExit):
        proposals.await_proposal(engine, proposal_id, poll_seconds=0.02)

    proposal = _proposal(engine, proposal_id)
    assert proposal.status is models.ProposalStatus.DRAFT
    assert proposal.waiting_pid is None


_Setup = collections.abc.Callable[[sqlalchemy.Engine], None]


def _prune_b(engine: sqlalchemy.Engine) -> None:
    with pytest.raises(core.PruneConfirmationNeededError) as needed:
        core.prune_branch(engine, 3)
    core.prune_branch(engine, 3, confirmed=needed.value.change.token)


def _c_doing(engine: sqlalchemy.Engine) -> None:
    try:
        core.set_status(engine, 4, models.Status.DOING)
    except core.StatusConfirmationNeededError as needed:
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
    "edit_estimate": (_nothing, {"branch_id": 2, "size": "s"}),
    "attach_document": (
        _nothing,
        {"branch_id": 2, "document": "design", "path": "d.md"},
    ),
}


def test_cases_cover_every_operation() -> None:
    assert set(_CASES) == set(proposals.OPERATIONS)


@pytest.mark.parametrize("operation", sorted(_CASES))
def test_every_operation_round_trips(
    operation: str, engine: sqlalchemy.Engine, user: sqlalchemy.Engine
) -> None:
    setup, arguments = _CASES[operation]
    setup(engine)

    proposal_id = _propose(engine, operation, arguments).proposal_id

    assert proposals.accept(user, proposal_id) is models.ProposalStatus.ACCEPTED


def test_proposal_allowed_after_answer(
    engine: sqlalchemy.Engine, user: sqlalchemy.Engine
) -> None:
    proposals.reject(user, _rename(engine), "")

    _propose(engine, "edit_goal", {"branch_id": 3, "goal": "g"})

    assert _proposal_count(engine) == 2


def test_proposal_allowed_when_waiting_command_died(engine: sqlalchemy.Engine) -> None:
    _set_waiting_pid(engine, _rename(engine), 2**22 + 12345)

    _propose(engine, "edit_goal", {"branch_id": 3, "goal": "g"})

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


def _draft(engine: sqlalchemy.Engine) -> models.Proposal | None:
    with sqlalchemy.orm.Session(engine) as session:
        return session.scalars(
            sqlalchemy.select(models.Proposal).where(
                models.Proposal.status == models.ProposalStatus.DRAFT
            )
        ).one_or_none()


def _drafted(
    engine: sqlalchemy.Engine, operation: str, **arguments: object
) -> proposals.Drafted:
    result = proposals.draft_if_needed(engine, proposals.Step(operation, arguments))
    assert isinstance(result, proposals.Drafted)
    return result


class TestDraft:
    def test_status_with_side_effects_opens_draft(
        self, engine: sqlalchemy.Engine
    ) -> None:
        drafted = _drafted(engine, "set_status", branch_id=3, status="doing")

        assert drafted is not None
        assert drafted.opened
        assert _branch(engine, 3).status is models.Status.TODO
        draft = _draft(engine)
        assert draft is not None
        assert "#3 moves above its todo siblings" in draft.summaries[0]

    def test_status_without_side_effects_applies_directly(
        self, engine: sqlalchemy.Engine
    ) -> None:
        step = proposals.Step("set_status", {"branch_id": 4, "status": "doing"})

        assert proposals.draft_if_needed(engine, step) == proposals.Applied("")
        assert _branch(engine, 4).status is models.Status.DOING
        assert _draft(engine) is None

    def test_ask_first_opens_draft(self, engine: sqlalchemy.Engine) -> None:
        drafted = _drafted(engine, "edit_title", branch_id=2, title="X")

        assert drafted is not None
        assert drafted.opened
        assert _branch(engine, 2).title == "A"
        draft = _draft(engine)
        assert draft is not None
        assert draft.summaries == ['Rename #2 to "X"']

    @pytest.mark.parametrize(
        ("operation", "arguments", "field"),
        [
            pytest.param("edit_goal", {"branch_id": 3, "goal": "g"}, "goal", id="ask"),
            pytest.param(
                "edit_estimate", {"branch_id": 3, "size": "s"}, "estimate", id="free"
            ),
        ],
    )
    def test_second_change_joins(
        self,
        engine: sqlalchemy.Engine,
        operation: str,
        arguments: dict[str, object],
        field: str,
    ) -> None:
        _drafted(engine, "edit_title", branch_id=2, title="X")
        before = getattr(_branch(engine, 3), field)

        drafted = _drafted(engine, operation, **arguments)

        assert drafted is not None
        assert not drafted.opened
        assert getattr(_branch(engine, 3), field) == before
        draft = _draft(engine)
        assert draft is not None
        assert len(draft.operations) == 2

    def test_free_change_direct_without_draft(self, engine: sqlalchemy.Engine) -> None:
        step = proposals.Step("edit_estimate", {"branch_id": 2, "size": "s"})

        assert proposals.draft_if_needed(engine, step) == proposals.Applied("")
        assert _branch(engine, 2).estimate is models.Size.S
        assert _draft(engine) is None
        core.undo(engine)
        assert _branch(engine, 2).estimate is None

    def test_ask_first_set_status_and_details(self) -> None:
        assert proposals.asks_first(
            proposals.Step("set_status", {"branch_id": 2, "status": "todo"})
        )
        assert not proposals.asks_first(
            proposals.Step("set_status", {"branch_id": 2, "status": "doing"})
        )
        assert proposals.asks_first(
            proposals.Step("edit_details", {"branch_id": 2, "details": "d"})
        )
        assert not proposals.asks_first(
            proposals.Step(
                "edit_details", {"branch_id": 2, "details": "d", "append": True}
            )
        )

    def test_invalid_step_leaves_draft(self, engine: sqlalchemy.Engine) -> None:
        _drafted(engine, "edit_title", branch_id=2, title="X")

        with pytest.raises(core.EmptyTitleError):
            _drafted(engine, "edit_title", branch_id=3, title="")

        draft = _draft(engine)
        assert draft is not None
        assert len(draft.operations) == 1

    def test_broken_draft_names_discard(
        self, engine: sqlalchemy.Engine, user: sqlalchemy.Engine
    ) -> None:
        _drafted(engine, "edit_title", branch_id=3, title="X")
        _prune_b(user)

        with pytest.raises(proposals.DraftBrokenError) as broken:
            _drafted(engine, "edit_goal", branch_id=2, goal="g")

        assert "bonsai discard" in str(broken.value)

    def test_branch_then_estimate_new_branch(
        self, engine: sqlalchemy.Engine, user: sqlalchemy.Engine
    ) -> None:
        created = _drafted(engine, "create_branch", parent_id=1, title="New")
        assert created is not None
        assert created.output == "5"
        _drafted(engine, "edit_estimate", branch_id=5, size="s")

        proposal_id = proposals.commit(engine)

        assert proposals.accept(user, proposal_id) is models.ProposalStatus.ACCEPTED
        assert _branch(engine, 5).estimate is models.Size.S

    def test_id_counter_change_makes_stale(
        self, engine: sqlalchemy.Engine, user: sqlalchemy.Engine
    ) -> None:
        _drafted(engine, "create_branch", parent_id=1, title="New")
        proposal_id = proposals.commit(engine)
        core.create_branch(user, 1, "Meanwhile")
        core.undo(user)

        assert proposals.accept(user, proposal_id) is models.ProposalStatus.STALE

    def test_commit_without_draft(self, engine: sqlalchemy.Engine) -> None:
        with pytest.raises(proposals.NoDraftError):
            proposals.commit(engine)

    def test_discard(self, engine: sqlalchemy.Engine) -> None:
        _drafted(engine, "edit_title", branch_id=2, title="X")

        assert proposals.discard(engine) == 1

        assert _draft(engine) is None
        with pytest.raises(proposals.NoDraftError):
            proposals.discard(engine)

    def test_waiting_refuses_draft_and_free(self, engine: sqlalchemy.Engine) -> None:
        _drafted(engine, "edit_title", branch_id=2, title="X")
        waiting = proposals.commit(engine)

        with pytest.raises(proposals.ProposalWaitingError, match=f"#{waiting}\\b"):
            _drafted(engine, "edit_goal", branch_id=3, goal="g")
        with pytest.raises(proposals.ProposalWaitingError):
            _drafted(engine, "edit_estimate", branch_id=3, size="s")

    def test_commit_recomputes_tokens(
        self, engine: sqlalchemy.Engine, user: sqlalchemy.Engine
    ) -> None:
        _drafted(engine, "prune_branch", branch_id=2)
        _c_doing(user)

        proposal_id = proposals.commit(engine)

        stored = _proposal(engine, proposal_id).operations[0]["arguments"]
        assert isinstance(stored, dict)
        with pytest.raises(core.PruneConfirmationNeededError) as needed:
            core.prune_branch(engine, 2)
        assert stored["confirmed"] == needed.value.change.token
        assert proposals.accept(user, proposal_id) is models.ProposalStatus.ACCEPTED


def test_drafted_counts_changes(engine: sqlalchemy.Engine) -> None:
    _drafted(engine, "edit_title", branch_id=2, title="X")

    drafted = _drafted(engine, "edit_estimate", branch_id=2, size="s")

    assert drafted is not None
    assert drafted.changes == 2


class TestPreview:
    @staticmethod
    def _marks(
        engine: sqlalchemy.Engine, operation: str, arguments: dict[str, object]
    ) -> dict[int, layout.Mark | None]:
        proposal_id = _propose(engine, operation, arguments).proposal_id
        nodes = proposals.preview(engine, _proposal(engine, proposal_id))
        assert nodes is not None
        return {node.id: node.mark for node in nodes}

    def test_new(self, engine: sqlalchemy.Engine) -> None:
        marks = self._marks(engine, "create_branch", {"parent_id": 2, "title": "N"})

        assert marks == {1: None, 2: None, 3: None, 4: None, 5: layout.Mark.NEW}

    def test_moved_by_reparent(self, engine: sqlalchemy.Engine) -> None:
        marks = self._marks(engine, "reparent_branch", {"branch_id": 4, "parent_id": 3})

        assert marks[4] is layout.Mark.MOVED
        assert marks[2] is None

    def test_moved_by_rank(self, engine: sqlalchemy.Engine) -> None:
        marks = self._marks(
            engine,
            "move_branch",
            {"branch_id": 3, "placement": "above", "target_id": 4},
        )

        assert marks == {1: None, 2: None, 3: layout.Mark.MOVED, 4: None}

    def test_changed_title(self, engine: sqlalchemy.Engine) -> None:
        marks = self._marks(engine, "edit_title", {"branch_id": 2, "title": "X"})

        assert marks == {1: None, 2: layout.Mark.CHANGED, 3: None, 4: None}

    def test_status_cascade_marks_parent(self, engine: sqlalchemy.Engine) -> None:
        marks = self._marks(engine, "set_status", {"branch_id": 4, "status": "doing"})

        assert marks[4] is layout.Mark.CHANGED
        assert marks[2] is layout.Mark.CHANGED

    def test_pruned_with_sub_branches(self, engine: sqlalchemy.Engine) -> None:
        marks = self._marks(engine, "prune_branch", {"branch_id": 2})

        assert marks == {
            1: None,
            2: layout.Mark.PRUNED,
            3: None,
            4: layout.Mark.PRUNED,
        }

    def test_restored_is_new(self, engine: sqlalchemy.Engine) -> None:
        with pytest.raises(core.PruneConfirmationNeededError) as needed:
            core.prune_branch(engine, 3)
        core.prune_branch(engine, 3, confirmed=needed.value.change.token)

        marks = self._marks(engine, "restore_branch", {"branch_id": 3, "parent_id": 1})

        assert marks[3] is layout.Mark.NEW

    def test_changes_nothing(self, engine: sqlalchemy.Engine) -> None:
        proposal_id = _propose(
            engine, "create_branch", {"parent_id": 2, "title": "N"}
        ).proposal_id
        with sqlalchemy.orm.Session(engine) as session:
            before = proposals.fingerprint(session)
        changes = _change_count(engine)

        proposals.preview(engine, _proposal(engine, proposal_id))

        with sqlalchemy.orm.Session(engine) as session:
            assert proposals.fingerprint(session) == before
        assert _change_count(engine) == changes

    def test_none_when_tree_changed(self, engine: sqlalchemy.Engine) -> None:
        proposal_id = _rename(engine)
        core.edit_title(engine, 3, "Y")

        assert proposals.preview(engine, _proposal(engine, proposal_id)) is None

    def test_none_for_unknown_operation(self, engine: sqlalchemy.Engine) -> None:
        proposal_id = _insert_pending(engine, proposals.Step("gone", {}))

        assert proposals.preview(engine, _proposal(engine, proposal_id)) is None


def test_create_branch_summary_names_new_id(engine: sqlalchemy.Engine) -> None:
    proposal_id = _propose(
        engine, "create_branch", {"parent_id": 2, "title": "N"}
    ).proposal_id

    assert _proposal(engine, proposal_id).summaries == ["Add #5 under #2"]


def test_accept_stored_tie_move_is_stale(
    engine: sqlalchemy.Engine, user: sqlalchemy.Engine
) -> None:
    proposal_id = _insert_pending(
        engine,
        proposals.Step(
            "move_branch", {"branch_id": 3, "placement": "tie", "target_id": 2}
        ),
    )

    assert proposals.accept(user, proposal_id) is models.ProposalStatus.STALE


def test_preview_branch_shows_new_branch(engine: sqlalchemy.Engine) -> None:
    drafted = _propose(engine, "create_branch", {"parent_id": 2, "title": "N"})
    (proposal,) = proposals.pending(engine)

    branch = proposals.preview_branch(engine, proposal, int(drafted.output))

    assert branch is not None
    assert branch.title == "N"
    assert branch.parent is not None
    assert branch.parent.id == 2
    assert _proposal_count(engine) == 1


def test_preview_branch_shows_proposed_title(engine: sqlalchemy.Engine) -> None:
    _rename(engine)
    (proposal,) = proposals.pending(engine)

    branch = proposals.preview_branch(engine, proposal, 2)

    assert branch is not None
    assert branch.title == "X"
    assert _branch(engine, 2).title == "A"


def test_preview_branch_none_when_stale(
    engine: sqlalchemy.Engine, user: sqlalchemy.Engine
) -> None:
    _rename(engine)
    (proposal,) = proposals.pending(engine)
    core.edit_title(user, 3, "Changed")

    assert proposals.preview_branch(engine, proposal, 2) is None
