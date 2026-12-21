import concurrent.futures
import os
import pathlib

import pytest
import sqlalchemy
from conftest import make_project, wait_for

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


DESIGN = models.Document.DESIGN
PLAN = models.Document.PLAN


@pytest.fixture
def designed(linked: sqlalchemy.Engine) -> sqlalchemy.Engine:
    """Branch A (2) linked to ``s1``, with a design waiting; the session was told."""
    core.attach_document(linked, 2, "design", "d.md")
    return linked


class TestNoteDocuments:
    def test_design_approved(
        self, designed: sqlalchemy.Engine, user: sqlalchemy.Engine
    ) -> None:
        core.approve_document(user, 2, DESIGN)

        assert notes.note(designed, "s1") == _line("design approved")

    def test_plan_approved_with_build(
        self, linked: sqlalchemy.Engine, user: sqlalchemy.Engine
    ) -> None:
        core.attach_document(linked, 2, "plan", "p.md")

        core.approve_document(user, 2, PLAN, models.BuildMode.SUBAGENTS)

        assert notes.note(linked, "s1") == _line("plan approved: subagents")

    def test_changes_requested_with_thread(
        self, designed: sqlalchemy.Engine, user: sqlalchemy.Engine
    ) -> None:
        thread = core.request_changes(user, 2, DESIGN, "shorter")

        assert notes.note(designed, "s1") == _line(
            f"design: changes requested; new comment in thread {thread}"
        )

    def test_after_field_names(
        self, designed: sqlalchemy.Engine, user: sqlalchemy.Engine
    ) -> None:
        core.edit_goal(user, 2, "new goal")

        core.approve_document(user, 2, DESIGN)

        assert notes.note(designed, "s1") == _line("goal; design approved")

    def test_agent_attach_not_reported(self, designed: sqlalchemy.Engine) -> None:
        assert notes.note(designed, "s1") is None

    def test_entry_without_document_keys(
        self, linked: sqlalchemy.Engine, user: sqlalchemy.Engine
    ) -> None:
        core.edit_goal(user, 2, "old entry")
        with linked.begin() as connection:
            change = connection.execute(
                sqlalchemy.select(models.Change).order_by(models.Change.id.desc())
            ).first()
            assert change is not None
            rows = [
                {
                    **row,
                    "before": _without_documents(row["before"]),
                    "after": _without_documents(row["after"]),
                }
                for row in change.rows
            ]
            connection.execute(
                sqlalchemy.update(models.Change)
                .where(models.Change.id == change.id)
                .values(rows=rows)
            )

        assert notes.note(linked, "s1") == _line("goal")


def _without_documents(image: dict[str, object] | None) -> dict[str, object] | None:
    if image is None:
        return None
    return {k: v for k, v in image.items() if not k.startswith(("design", "plan"))}


def _awaiting_pid(engine: sqlalchemy.Engine) -> int | None:
    with engine.connect() as connection:
        return connection.scalar(
            sqlalchemy.select(models.SessionCursor.awaiting_pid).where(
                models.SessionCursor.session_id == "s1"
            )
        )


class TestAwaitNote:
    def test_returns_pending_at_once(
        self, designed: sqlalchemy.Engine, user: sqlalchemy.Engine
    ) -> None:
        core.approve_document(user, 2, DESIGN)

        line = notes.await_note(designed, "s1", 2)

        assert line == _line("design approved")
        assert notes.note(designed, "s1") is None

    def test_wakes_on_approval(
        self, designed: sqlalchemy.Engine, user: sqlalchemy.Engine
    ) -> None:
        with concurrent.futures.ThreadPoolExecutor(1) as pool:
            waiting = pool.submit(
                notes.await_note, designed, "s1", 2, poll_seconds=0.05
            )
            assert wait_for(lambda: _awaiting_pid(designed) == os.getpid())

            core.approve_document(user, 2, DESIGN)

            assert waiting.result(timeout=5) == _line("design approved")
        assert _awaiting_pid(designed) is None

    def test_wakes_on_user_comment(
        self, linked: sqlalchemy.Engine, user: sqlalchemy.Engine
    ) -> None:
        with concurrent.futures.ThreadPoolExecutor(1) as pool:
            waiting = pool.submit(notes.await_note, linked, "s1", 2, poll_seconds=0.05)
            assert wait_for(lambda: _awaiting_pid(linked) == os.getpid())

            thread = core.start_thread(user, 2, "question")

            assert waiting.result(timeout=5) == _line(f"new comment in thread {thread}")

    def test_detail_edit_alone_keeps_waiting(
        self, designed: sqlalchemy.Engine, user: sqlalchemy.Engine
    ) -> None:
        with concurrent.futures.ThreadPoolExecutor(1) as pool:
            waiting = pool.submit(
                notes.await_note, designed, "s1", 2, poll_seconds=0.05
            )
            assert wait_for(lambda: _awaiting_pid(designed) == os.getpid())
            core.edit_details(user, 2, "more")
            assert not wait_for(waiting.done, seconds=0.3)

            core.approve_document(user, 2, DESIGN)

            assert waiting.result(timeout=5) == _line("details; design approved")

    def test_refuses_other_branch(self, linked: sqlalchemy.Engine) -> None:
        with pytest.raises(notes.NotSessionBranchError):
            notes.await_note(linked, "s1", 3)


class TestNoteWhileAwaiting:
    def test_silent_while_wait_runs(
        self, designed: sqlalchemy.Engine, user: sqlalchemy.Engine
    ) -> None:
        with designed.begin() as connection:
            connection.execute(
                sqlalchemy.update(models.SessionCursor).values(awaiting_pid=os.getpid())
            )
        core.approve_document(user, 2, DESIGN)

        assert notes.note(designed, "s1") is None
        assert notes.await_note(designed, "s1", 2) == _line("design approved")

    def test_reports_after_dead_wait(
        self, designed: sqlalchemy.Engine, user: sqlalchemy.Engine
    ) -> None:
        with designed.begin() as connection:
            connection.execute(
                sqlalchemy.update(models.SessionCursor).values(awaiting_pid=2**22 + 1)
            )
        core.approve_document(user, 2, DESIGN)

        assert notes.note(designed, "s1") == _line("design approved")


class TestDecisionUndo:
    def test_undone_approval_reported(
        self, designed: sqlalchemy.Engine, user: sqlalchemy.Engine
    ) -> None:
        core.approve_document(user, 2, DESIGN)
        notes.note(designed, "s1")

        core.undo(user)

        assert notes.note(designed, "s1") == _line("design waiting for approval again")

    def test_redo_reports_approval_again(
        self, designed: sqlalchemy.Engine, user: sqlalchemy.Engine
    ) -> None:
        core.approve_document(user, 2, DESIGN)
        notes.note(designed, "s1")
        core.undo(user)
        notes.note(designed, "s1")

        core.redo(user)

        assert notes.note(designed, "s1") == _line("design approved")

    def test_agent_reattach_after_changes_not_reported(
        self, designed: sqlalchemy.Engine, user: sqlalchemy.Engine
    ) -> None:
        core.request_changes(user, 2, DESIGN, "shorter")
        notes.note(designed, "s1")

        core.attach_document(designed, 2, "design", "d2.md")

        assert notes.note(designed, "s1") is None

    def test_await_wakes_on_undo(
        self, designed: sqlalchemy.Engine, user: sqlalchemy.Engine
    ) -> None:
        core.approve_document(user, 2, DESIGN)
        notes.note(designed, "s1")
        with concurrent.futures.ThreadPoolExecutor(1) as pool:
            waiting = pool.submit(
                notes.await_note, designed, "s1", 2, poll_seconds=0.05
            )
            assert wait_for(lambda: _awaiting_pid(designed) == os.getpid())

            core.undo(user)

            assert waiting.result(timeout=5) == _line(
                "design waiting for approval again"
            )


@pytest.fixture
def owner(tmp_path: pathlib.Path) -> sqlalchemy.Engine:
    """Root #1; #2 owned by ``s1`` with #4 (and #6 under it) and #5; outside #3."""
    path = make_project(tmp_path, (1, "A"), (1, "B"), (2, "C"), (2, "D"), (4, "E"))
    engine = db.open_database(path)
    core.link_session(engine, 2, "s1")
    core.set_owned(engine, 2, True)
    return engine


@pytest.fixture
def owner_user(owner: sqlalchemy.Engine) -> sqlalchemy.Engine:
    return db.open_database(
        pathlib.Path(owner.url.database or ""), actor=models.Actor.USER
    )


def _line_of(branch_id: int, parts: str) -> str:
    return (
        f"Since your last turn the user changed #{branch_id}: {parts}. "
        f"Run bonsai show {branch_id}."
    )


class TestNoteOwned:
    def test_reports_each_descendant(
        self, owner: sqlalchemy.Engine, owner_user: sqlalchemy.Engine
    ) -> None:
        core.edit_title(owner_user, 6, "E2")
        core.edit_title(owner_user, 4, "C2")

        line = notes.note(owner, "s1")

        assert line == f"{_line_of(4, 'title')} {_line_of(6, 'title')}"

    def test_own_branch_first(
        self, owner: sqlalchemy.Engine, owner_user: sqlalchemy.Engine
    ) -> None:
        core.edit_title(owner_user, 4, "C2")
        core.edit_title(owner_user, 2, "A2")

        line = notes.note(owner, "s1")

        assert line == f"{_line_of(2, 'title')} {_line_of(4, 'title')}"

    def test_outside_not_reported(
        self, owner: sqlalchemy.Engine, owner_user: sqlalchemy.Engine
    ) -> None:
        core.edit_title(owner_user, 3, "B2")

        assert notes.note(owner, "s1") is None

    def test_seen_kept_per_branch(
        self, owner: sqlalchemy.Engine, owner_user: sqlalchemy.Engine
    ) -> None:
        core.attach_document(owner, 2, "design", "a.md")
        core.attach_document(owner, 4, "design", "c.md")
        assert notes.note(owner, "s1") is None

        core.approve_document(owner_user, 4, DESIGN)

        assert notes.note(owner, "s1") == _line_of(4, "design approved")
        assert notes.note(owner, "s1") is None

    def test_child_status_told_once(
        self, owner: sqlalchemy.Engine, owner_user: sqlalchemy.Engine
    ) -> None:
        core.set_status(owner_user, 6, DOING)

        line = notes.note(owner, "s1")

        assert line == (
            f"{_line_of(2, 'status')} {_line_of(4, 'status')} {_line_of(6, 'status')}"
        )

    def test_parent_silent_when_only_child_status(
        self, owner: sqlalchemy.Engine, owner_user: sqlalchemy.Engine
    ) -> None:
        core.set_status(owner_user, 6, DONE)

        line = notes.note(owner, "s1")

        assert line == _line_of(6, "status")

    def test_child_added_kept(
        self, owner: sqlalchemy.Engine, owner_user: sqlalchemy.Engine
    ) -> None:
        child = core.create_branch(owner_user, 4, "F")
        core.set_status(owner_user, child, DONE)

        line = notes.note(owner, "s1")

        assert line == (
            f"{_line_of(4, f'child #{child} added')} {_line_of(child, 'status')}"
        )


class TestAwaitOwned:
    def test_descendant_returns_on_approval(
        self, owner: sqlalchemy.Engine, owner_user: sqlalchemy.Engine
    ) -> None:
        core.attach_document(owner, 4, "design", "c.md")
        with concurrent.futures.ThreadPoolExecutor(1) as pool:
            waiting = pool.submit(notes.await_note, owner, "s1", 4, poll_seconds=0.05)
            assert wait_for(lambda: _awaiting_pid(owner) == os.getpid())
            core.edit_title(owner_user, 5, "D2")
            assert not wait_for(waiting.done, seconds=0.3)

            core.approve_document(owner_user, 4, DESIGN)

            assert waiting.result(timeout=5) == (
                f"{_line_of(4, 'design approved')} {_line_of(5, 'title')}"
            )

    def test_outside_scope_refused(self, owner: sqlalchemy.Engine) -> None:
        with pytest.raises(notes.NotSessionBranchError):
            notes.await_note(owner, "s1", 3)


class TestOwnedEdges:
    def test_await_ends_when_branch_pruned(
        self, owner: sqlalchemy.Engine, owner_user: sqlalchemy.Engine
    ) -> None:
        with concurrent.futures.ThreadPoolExecutor(1) as pool:
            waiting = pool.submit(notes.await_note, owner, "s1", 5, poll_seconds=0.05)
            assert wait_for(lambda: _awaiting_pid(owner) == os.getpid())

            core.prune_branch(owner_user, 5, confirmed=core.Prune(5, ()).token)

            assert waiting.result(timeout=5) == _line_of(2, "child #5 pruned")

    def test_decision_right_after_handover_reported(
        self, tmp_path: pathlib.Path
    ) -> None:
        path = make_project(tmp_path, (1, "A"), (2, "C"))
        agent = db.open_database(path)
        user = db.open_database(path, actor=models.Actor.USER)
        core.link_session(agent, 2, "s1")
        core.attach_document(agent, 3, "design", "c.md")
        core.set_owned(user, 2, True)

        core.approve_document(user, 3, DESIGN)

        assert notes.note(agent, "s1") == _line_of(3, "design approved")
