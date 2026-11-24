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
