import datetime
import pathlib

import pytest
import sqlalchemy
import sqlalchemy.exc
import sqlalchemy.orm

from saikei import db, models


@pytest.fixture
def engine(tmp_path: pathlib.Path) -> sqlalchemy.Engine:
    return db.open_database(tmp_path / "bonsai.db")


class TestBranch:
    def test_happy_path(self, engine: sqlalchemy.Engine) -> None:
        pruned_at = datetime.datetime(2026, 11, 22, 12, 30)
        with sqlalchemy.orm.Session(engine) as session:
            root = models.Branch(title="Ship v1", rank=1)
            session.add(root)
            session.flush()
            child = models.Branch(
                parent_id=root.id,
                title="Tree view",
                goal="**md**",
                status=models.Status.DOING,
                rank=3,
                pruned_at=pruned_at,
            )
            session.add(child)
            session.commit()
            root_id, child_id = root.id, child.id

        with sqlalchemy.orm.Session(engine) as session:
            loaded = session.get_one(models.Branch, child_id)

            assert loaded.parent_id == root_id
            assert loaded.title == "Tree view"
            assert loaded.goal == "**md**"
            assert loaded.status is models.Status.DOING
            assert loaded.rank == 3
            assert loaded.pruned_at == pruned_at
            assert isinstance(loaded.created_at, datetime.datetime)
            assert isinstance(loaded.updated_at, datetime.datetime)

    def test_defaults(self, engine: sqlalchemy.Engine) -> None:
        with sqlalchemy.orm.Session(engine) as session:
            goal = models.Branch(title="Root", rank=1)
            session.add(goal)
            session.commit()
            goal_id = goal.id

        with sqlalchemy.orm.Session(engine) as session:
            loaded = session.get_one(models.Branch, goal_id)

            assert loaded.goal == ""
            assert loaded.status is models.Status.TODO
            assert loaded.pruned_at is None
            assert loaded.parent_id is None

    def test_rejects_missing_parent(self, engine: sqlalchemy.Engine) -> None:
        with sqlalchemy.orm.Session(engine) as session:
            session.add(models.Branch(parent_id=999, title="Orphan", rank=1))

            with pytest.raises(sqlalchemy.exc.IntegrityError):
                session.commit()


def test_size_presentation() -> None:
    assert [(size.label, size.pie, size.time) for size in models.Size] == [
        ("XS", "○", "≪1h"),
        ("S", "◔", "~1h"),
        ("M", "◑", "~1 day"),
        ("L", "◕", "~1 week"),
        ("XL", "●", "≫1 week"),
    ]
