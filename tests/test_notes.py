import pathlib

import pytest
import sqlalchemy

from saikei import core, db, models, notes

DOING = models.Status.DOING
DONE = models.Status.DONE


@pytest.fixture
def agent(database: pathlib.Path) -> sqlalchemy.Engine:
    """Root (1) with A (2) and B (3) under it, and C (4) under A; writes as the agent."""
    return db.open_database(database)


@pytest.fixture
def user(database: pathlib.Path) -> sqlalchemy.Engine:
    """The same project, writing as the user."""
    return db.open_database(database, actor=models.Actor.USER)


@pytest.fixture
def linked(agent: sqlalchemy.Engine) -> sqlalchemy.Engine:
    """Branch A (2) linked to session ``s1``."""
    core.link_session(agent, 2, "s1")
    return agent


def _line(parts: str) -> str:
    return f"Since your last turn the user changed #2: {parts}. Run bonsai show 2."


class TestNote:
    def test_happy_path(
        self, linked: sqlalchemy.Engine, user: sqlalchemy.Engine
    ) -> None:
        core.edit_goal(user, 2, "new goal")
        core.edit_details(user, 2, "new details")

        line = notes.note(linked, "s1")

        assert line == _line("goal, details")
        assert notes.note(linked, "s1") is None

    def test_no_branch_no_note(self, linked: sqlalchemy.Engine) -> None:
        assert notes.note(linked, "other") is None

    def test_nothing_new(self, linked: sqlalchemy.Engine) -> None:
        assert notes.note(linked, "s1") is None

    def test_fields_in_fixed_order(
        self, linked: sqlalchemy.Engine, user: sqlalchemy.Engine
    ) -> None:
        core.edit_estimate(user, 2, models.Size.S)
        core.edit_title(user, 2, "A2")

        assert notes.note(linked, "s1") == _line("title, estimate")

    def test_agent_change_not_reported(self, linked: sqlalchemy.Engine) -> None:
        core.edit_goal(linked, 2, "agent goal")

        assert notes.note(linked, "s1") is None

    def test_rank_move_not_reported(
        self, linked: sqlalchemy.Engine, user: sqlalchemy.Engine
    ) -> None:
        core.move_branch(user, 3, core.Placement.ABOVE, 4)

        assert notes.note(linked, "s1") is None

    def test_user_comment(
        self, linked: sqlalchemy.Engine, user: sqlalchemy.Engine
    ) -> None:
        thread = core.start_thread(user, 2, "question")

        assert notes.note(linked, "s1") == _line(f"new comment in thread {thread}")

    def test_agent_comment_not_reported(self, linked: sqlalchemy.Engine) -> None:
        core.start_thread(linked, 2, "question")

        assert notes.note(linked, "s1") is None

    def test_other_branch_comment_not_reported(
        self, linked: sqlalchemy.Engine, user: sqlalchemy.Engine
    ) -> None:
        core.start_thread(user, 3, "question")

        assert notes.note(linked, "s1") is None

    def test_child_added_and_done(
        self, linked: sqlalchemy.Engine, user: sqlalchemy.Engine
    ) -> None:
        child = core.create_branch(user, 2, "D")
        core.set_status(user, child, DONE)

        assert notes.note(linked, "s1") == _line(
            f"child #{child} added; child #{child} now done"
        )

    def test_child_pruned(
        self, linked: sqlalchemy.Engine, user: sqlalchemy.Engine
    ) -> None:
        with pytest.raises(core.PruneConfirmationNeededError) as error:
            core.prune_branch(user, 4)
        core.prune_branch(user, 4, confirmed=error.value.prune.token)

        assert notes.note(linked, "s1") == _line("child #4 pruned")

    def test_undone_change_not_reported(
        self, linked: sqlalchemy.Engine, user: sqlalchemy.Engine
    ) -> None:
        core.edit_title(user, 2, "A2")
        core.undo(user)

        assert notes.note(linked, "s1") is None

    def test_no_cursor_starts_silent(
        self, linked: sqlalchemy.Engine, user: sqlalchemy.Engine
    ) -> None:
        with linked.begin() as connection:
            connection.execute(sqlalchemy.delete(models.SessionCursor))
        core.edit_goal(user, 2, "before the cursor")

        first = notes.note(linked, "s1")
        core.edit_title(user, 2, "A2")

        assert first is None
        assert notes.note(linked, "s1") == _line("title")

    def test_claim_starts_cursor(
        self, agent: sqlalchemy.Engine, user: sqlalchemy.Engine
    ) -> None:
        core.set_status(agent, 4, DOING, session_id="s1")
        core.edit_title(user, 4, "C2")

        assert notes.note(agent, "s1") == (
            "Since your last turn the user changed #4: title. Run bonsai show 4."
        )


class TestStartCursor:
    def test_happy_path(
        self, agent: sqlalchemy.Engine, user: sqlalchemy.Engine
    ) -> None:
        core.edit_goal(user, 2, "before")
        core.link_session(agent, 2, "s1")

        assert notes.note(agent, "s1") is None
