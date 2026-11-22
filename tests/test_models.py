import datetime
import pathlib

import pytest
import sqlalchemy
import sqlalchemy.exc
import sqlalchemy.orm

from aiprojman import db, models


@pytest.fixture
def engine(tmp_path: pathlib.Path) -> sqlalchemy.Engine:
    return db.open_database(tmp_path / "aiprojman.db")


class TestGoal:
    def test_happy_path(self, engine: sqlalchemy.Engine) -> None:
        # Arrange
        pruned_at = datetime.datetime(2026, 11, 22, 12, 30)
        with sqlalchemy.orm.Session(engine) as session:
            root = models.Goal(title="Ship v1", rank=1)
            session.add(root)
            session.flush()
            child = models.Goal(
                parent_id=root.id,
                title="Tree view",
                description="**md**",
                status=models.Status.DOING,
                rank=3,
                pruned_at=pruned_at,
            )
            session.add(child)
            session.commit()
            root_id, child_id = root.id, child.id

        # Act
        with sqlalchemy.orm.Session(engine) as session:
            loaded = session.get_one(models.Goal, child_id)

            # Assert
            assert loaded.parent_id == root_id
            assert loaded.title == "Tree view"
            assert loaded.description == "**md**"
            assert loaded.status is models.Status.DOING
            assert loaded.rank == 3
            assert loaded.pruned_at == pruned_at
            assert isinstance(loaded.created_at, datetime.datetime)
            assert isinstance(loaded.updated_at, datetime.datetime)

    def test_defaults(self, engine: sqlalchemy.Engine) -> None:
        # Arrange
        with sqlalchemy.orm.Session(engine) as session:
            goal = models.Goal(title="Root", rank=1)
            session.add(goal)
            session.commit()
            goal_id = goal.id

        # Act
        with sqlalchemy.orm.Session(engine) as session:
            loaded = session.get_one(models.Goal, goal_id)

            # Assert
            assert loaded.description == ""
            assert loaded.status is models.Status.TODO
            assert loaded.pruned_at is None
            assert loaded.parent_id is None

    def test_rejects_missing_parent(self, engine: sqlalchemy.Engine) -> None:
        # Arrange
        with sqlalchemy.orm.Session(engine) as session:
            session.add(models.Goal(parent_id=999, title="Orphan", rank=1))

            # Act / Assert
            with pytest.raises(sqlalchemy.exc.IntegrityError):
                session.commit()
