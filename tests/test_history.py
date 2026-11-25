import collections.abc
import datetime
import pathlib

import flask.testing
import pytest
import sqlalchemy
import sqlalchemy.orm
from conftest import make_project

from saikei import core, db, history, models, web


@pytest.fixture
def engine(database: pathlib.Path) -> sqlalchemy.Engine:
    """Root (1) with A (2) and B (3) under it, and C (4) under A; empty history."""
    engine = core.open_project(database.parent.parent)
    with engine.begin() as connection:
        connection.execute(sqlalchemy.delete(models.Change))
    return engine


def _changes(engine: sqlalchemy.Engine) -> list[models.Change]:
    with sqlalchemy.orm.Session(engine) as session:
        return list(
            session.scalars(sqlalchemy.select(models.Change).order_by(models.Change.id))
        )


def _row_keys(change: models.Change) -> list[tuple[str, int]]:
    return [(row["table"], row["key"]["id"]) for row in change.rows]  # type: ignore[index]


def _set_status(
    engine: sqlalchemy.Engine, branch_id: int, status: models.Status
) -> core.StatusChange:
    try:
        return core.set_status(engine, branch_id, status)
    except core.ConfirmationNeededError as error:
        return core.set_status(engine, branch_id, status, confirmed=error.change.token)


def _prune(engine: sqlalchemy.Engine, branch_id: int) -> None:
    try:
        core.prune_branch(engine, branch_id)
    except core.PruneConfirmationNeededError as error:
        core.prune_branch(engine, branch_id, confirmed=error.prune.token)


class TestRecording:
    def test_one_entry_per_action(self, engine: sqlalchemy.Engine) -> None:
        child_id = core.create_branch(engine, 1, "X")

        [change] = _changes(engine)
        assert change.label == "add “X” under #1"
        assert change.actor is models.Actor.AGENT
        assert change.undone is False
        new = [row for row in change.rows if row["key"] == {"id": child_id}]
        assert len(new) == 1
        assert new[0]["before"] is None
        assert new[0]["after"]["title"] == "X"  # type: ignore[index]
        # every branch above the trunk shifted up a row
        assert {key for _, key in _row_keys(change)} == {2, 3, 4, child_id}

    def test_status_change_with_promotions_is_one_entry(
        self, engine: sqlalchemy.Engine
    ) -> None:
        change = _set_status(engine, 4, models.Status.DOING)

        [entry] = _changes(engine)
        assert entry.label == "status #4 → doing"
        assert set(change.promoted) <= {key for _, key in _row_keys(entry)}

    def test_labels(self, engine: sqlalchemy.Engine) -> None:
        core.edit_title(engine, 2, "A2")
        core.edit_goal(engine, 2, "why")
        core.move_branch(engine, 3, core.Placement.ABOVE, 4)
        _prune(engine, 3)

        assert [change.label for change in _changes(engine)] == [
            "title #2",
            "goal #2",
            "move #3",
            "prune #3",
        ]

    def test_no_change_no_entry(self, engine: sqlalchemy.Engine) -> None:
        core.edit_title(engine, 2, "A")

        assert _changes(engine) == []

    def test_new_entry_clears_undone(self, engine: sqlalchemy.Engine) -> None:
        core.edit_title(engine, 2, "A2")
        with engine.begin() as connection:
            connection.execute(sqlalchemy.update(models.Change).values(undone=True))

        core.edit_goal(engine, 2, "why")

        assert [change.label for change in _changes(engine)] == ["goal #2"]

    def test_no_change_keeps_undone(self, engine: sqlalchemy.Engine) -> None:
        core.edit_title(engine, 2, "A2")
        with engine.begin() as connection:
            connection.execute(sqlalchemy.update(models.Change).values(undone=True))

        core.edit_title(engine, 2, "A2")

        assert [change.undone for change in _changes(engine)] == [True]

    def test_failed_action_records_nothing(self, engine: sqlalchemy.Engine) -> None:
        with pytest.raises(core.EmptyTitleError):
            core.edit_title(engine, 2, " ")
        with pytest.raises(core.BranchNotFoundError):
            core.edit_goal(engine, 99, "x")

        assert _changes(engine) == []

    def test_web_engine_records_user(self, database: pathlib.Path) -> None:
        app = web.create_app(database)
        client: flask.testing.FlaskClient = app.test_client()

        response = client.post(
            "/branches/2/title", data={"title": "A2"}, headers={"HX-Request": "true"}
        )

        assert response.status_code == 200
        engine = core.open_project(database.parent.parent)
        assert [(c.label, c.actor) for c in _changes(engine)][-1] == (
            "title #2",
            models.Actor.USER,
        )

    def test_init_project_records_nothing(self, tmp_path: pathlib.Path) -> None:
        make_project(tmp_path)

        assert _changes(core.open_project(tmp_path)) == []


class TestBulkGuard:
    def test_bulk_update_in_write_session_raises(
        self, engine: sqlalchemy.Engine
    ) -> None:
        with (
            pytest.raises(history.BulkWriteError),
            db.write_session(engine, "bulk") as session,
        ):
            session.execute(sqlalchemy.update(models.Branch).values(rank=0))
            session.commit()

        assert _changes(engine) == []


def _rows(engine: sqlalchemy.Engine) -> list[dict[str, object]]:
    with engine.connect() as connection:
        return [
            dict(row)
            for row in connection.execute(
                sqlalchemy.select(models.Branch.__table__).order_by(models.Branch.id)
            ).mappings()
        ]


def _user_engine(engine: sqlalchemy.Engine) -> sqlalchemy.Engine:
    return engine.execution_options(**history.actor_option(models.Actor.USER))


_ACTIONS: dict[str, collections.abc.Callable[[sqlalchemy.Engine], object]] = {
    "create": lambda engine: core.create_branch(engine, 2, "New"),
    "move": lambda engine: core.move_branch(engine, 3, core.Placement.ABOVE, 4),
    "status": lambda engine: _set_status(engine, 4, models.Status.DOING),
    "status-demotes": lambda engine: (
        _set_status(engine, 4, models.Status.DOING),
        _set_status(engine, 3, models.Status.DOING),
    ),
    "done": lambda engine: _set_status(engine, 4, models.Status.DONE),
    "prune": lambda engine: _prune(engine, 2),
    "title": lambda engine: core.edit_title(engine, 2, "A2"),
    "goal": lambda engine: core.edit_goal(engine, 2, "why"),
    "details": lambda engine: core.edit_details(engine, 2, "ctx"),
}


class TestUndoRedo:
    def test_undo_of_change_recorded_before_a_column_existed(
        self, engine: sqlalchemy.Engine
    ) -> None:
        # Entries recorded before migration 0006 have images without ``details``.
        core.edit_goal(engine, 2, "why")
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "UPDATE change SET rows = (SELECT json_group_array(json_set(value,"
                " '$.before', json_remove(json_extract(value, '$.before'), '$.details'),"
                " '$.after', json_remove(json_extract(value, '$.after'), '$.details')))"
                " FROM json_each(change.rows))"
            )

        core.undo(engine)

        branch = core.get_branch(engine, 2)
        assert (branch.goal, branch.details) == ("", "")

    def test_undo_create_of_branch_with_threads_refused(
        self, engine: sqlalchemy.Engine
    ) -> None:
        branch_id = core.create_branch(engine, 1, "D")
        core.start_thread(engine, branch_id, "Q?")

        with pytest.raises(history.BranchHasThreadsError) as raised:
            core.undo(engine)

        assert str(raised.value) == (
            f"cannot undo “add “D” under #1”: branch #{branch_id} has comments"
        )
        assert core.get_branch(engine, branch_id).title == "D"
        assert not _changes(engine)[-1].undone

    def test_undo_create_of_branch_with_work_refused(
        self, engine: sqlalchemy.Engine
    ) -> None:
        branch_id = core.create_branch(engine, 1, "D")
        with engine.begin() as connection:
            connection.execute(
                sqlalchemy.insert(models.WorkSpan).values(
                    branch_id=branch_id,
                    session_id="s",
                    started_at=datetime.datetime(2026, 1, 1, 12, 0),
                    ended_at=datetime.datetime(2026, 1, 1, 12, 5),
                    confirmed=True,
                )
            )

        with pytest.raises(history.BranchHasWorkError) as raised:
            core.undo(engine)

        assert str(raised.value) == (
            f"cannot undo “add “D” under #1”: branch #{branch_id} has recorded work time"
        )
        assert core.get_branch(engine, branch_id).title == "D"
        assert not _changes(engine)[-1].undone

    def test_undo_create_of_branch_without_threads_still_works(
        self, engine: sqlalchemy.Engine
    ) -> None:
        with_thread = core.create_branch(engine, 1, "D")
        core.start_thread(engine, with_thread, "Q?")
        without = core.create_branch(engine, 1, "E")

        core.undo(engine)

        with pytest.raises(core.BranchNotFoundError):
            core.get_branch(engine, without)

    @pytest.mark.parametrize("action", list(_ACTIONS))
    def test_round_trip(self, engine: sqlalchemy.Engine, action: str) -> None:
        original = _rows(engine)
        _ACTIONS[action](engine)
        changed = _rows(engine)
        steps = len(_changes(engine))

        for _ in range(steps):
            core.undo(engine)
        assert _rows(engine) == original
        for _ in range(steps):
            core.redo(engine)
        assert _rows(engine) == changed

    def test_step_describes_entry(self, engine: sqlalchemy.Engine) -> None:
        core.edit_title(engine, 2, "A2")

        undone = core.undo(engine)
        redone = core.redo(engine)

        assert undone.summary == "undid: title #2 (agent)"
        assert redone.summary == "redid: title #2 (agent)"

    def test_redo_keeps_id(self, engine: sqlalchemy.Engine) -> None:
        child_id = core.create_branch(engine, 2, "New")

        core.undo(engine)
        assert child_id not in {row["id"] for row in _rows(engine)}
        core.redo(engine)

        assert any(
            row["id"] == child_id and row["title"] == "New" for row in _rows(engine)
        )

    def test_undone_id_not_reused(self, engine: sqlalchemy.Engine) -> None:
        child_id = core.create_branch(engine, 2, "New")
        core.undo(engine)

        assert core.create_branch(engine, 2, "Other") == child_id + 1
        with pytest.raises(history.NothingToRedoError):
            core.redo(engine)

    def test_nothing_to_undo(self, engine: sqlalchemy.Engine) -> None:
        with pytest.raises(history.NothingToUndoError, match="nothing to undo"):
            core.undo(engine)

    def test_nothing_to_redo(self, engine: sqlalchemy.Engine) -> None:
        core.edit_title(engine, 2, "A2")

        with pytest.raises(history.NothingToRedoError, match="nothing to redo"):
            core.redo(engine)

    def test_mismatch_refuses(self, engine: sqlalchemy.Engine) -> None:
        core.edit_title(engine, 2, "A2")
        with engine.begin() as connection:
            connection.execute(
                sqlalchemy.update(models.Branch)
                .where(models.Branch.id == 2)
                .values(title="outside")
            )
        rows = _rows(engine)

        with pytest.raises(
            history.HistoryMismatchError,
            match="cannot undo “title #2”: the tree changed outside the history",
        ):
            core.undo(engine)

        assert _rows(engine) == rows
        assert [change.undone for change in _changes(engine)] == [False]

    def test_agent_undo_of_user_entry_needs_token(
        self, engine: sqlalchemy.Engine
    ) -> None:
        core.edit_title(_user_engine(engine), 2, "A2")

        with pytest.raises(history.StepConfirmationNeededError) as raised:
            core.undo(engine)
        assert _rows(engine)[1]["title"] == "A2"
        assert str(raised.value) == "undo title #2 (user)"

        core.undo(engine, confirmed=raised.value.step.token)
        assert _rows(engine)[1]["title"] == "A"

    def test_stale_token_refused(self, engine: sqlalchemy.Engine) -> None:
        user = _user_engine(engine)
        core.edit_title(user, 2, "A2")
        with pytest.raises(history.StepConfirmationNeededError) as raised:
            core.undo(engine)
        core.edit_goal(user, 2, "why")

        with pytest.raises(history.StepConfirmationNeededError):
            core.undo(engine, confirmed=raised.value.step.token)
        assert _rows(engine)[1]["goal"] == "why"

    def test_token_not_valid_for_later_entry_with_same_position(
        self, engine: sqlalchemy.Engine
    ) -> None:
        user = _user_engine(engine)
        core.edit_title(user, 2, "A2")
        with pytest.raises(history.StepConfirmationNeededError) as raised:
            core.undo(engine)
        core.undo(user)
        core.edit_goal(user, 1, "keep me")  # replaces the undone entry

        with pytest.raises(history.StepConfirmationNeededError):
            core.undo(engine, confirmed=raised.value.step.token)
        assert _rows(engine)[0]["goal"] == "keep me"

    def test_agent_redo_of_user_entry_needs_token(
        self, engine: sqlalchemy.Engine
    ) -> None:
        user = _user_engine(engine)
        core.edit_title(user, 2, "A2")
        core.undo(user)

        with pytest.raises(history.StepConfirmationNeededError):
            core.redo(engine)

    def test_user_undo_of_agent_entry_runs(self, engine: sqlalchemy.Engine) -> None:
        core.edit_title(engine, 2, "A2")

        core.undo(_user_engine(engine))

        assert _rows(engine)[1]["title"] == "A"

    def test_undo_redo_record_no_entry(self, engine: sqlalchemy.Engine) -> None:
        core.edit_title(engine, 2, "A2")

        core.undo(engine)
        core.redo(engine)

        assert len(_changes(engine)) == 1
