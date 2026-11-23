import concurrent.futures
import multiprocessing
import pathlib
import shutil
import sqlite3

import alembic.autogenerate
import alembic.command
import alembic.runtime.migration
import alembic.script
import pytest
import sqlalchemy
import sqlalchemy.orm

from saikei import db, models


def _make_project(root: pathlib.Path) -> pathlib.Path:
    database = root / ".bonsai" / "bonsai.db"
    database.parent.mkdir(parents=True)
    database.touch()
    return database.resolve()


class TestFindDatabase:
    def test_happy_path(self, tmp_path: pathlib.Path) -> None:
        # Arrange
        expected = _make_project(tmp_path)

        # Act
        actual = db.find_database(tmp_path)

        # Assert
        assert actual == expected

    def test_finds_project_from_nested_folder(self, tmp_path: pathlib.Path) -> None:
        # Arrange
        expected = _make_project(tmp_path)
        nested = tmp_path / "a" / "b"
        nested.mkdir(parents=True)

        # Act
        actual = db.find_database(nested)

        # Assert
        assert actual == expected

    def test_starts_from_folder_of_a_file(self, tmp_path: pathlib.Path) -> None:
        # Arrange
        expected = _make_project(tmp_path)
        file = tmp_path / "a" / "notes.txt"
        file.parent.mkdir()
        file.touch()

        # Act
        actual = db.find_database(file)

        # Assert
        assert actual == expected

    def test_skips_folder_without_database_file(self, tmp_path: pathlib.Path) -> None:
        # Arrange
        expected = _make_project(tmp_path)
        nested = tmp_path / "a"
        (nested / ".bonsai").mkdir(parents=True)

        # Act
        actual = db.find_database(nested)

        # Assert
        assert actual == expected

    def test_raises_when_no_project(self, tmp_path: pathlib.Path) -> None:
        # Arrange / Act / Assert
        with pytest.raises(db.ProjectNotFoundError, match="no bonsai project found"):
            db.find_database(tmp_path)


def _current_revision(engine: sqlalchemy.Engine) -> str | None:
    with engine.connect() as connection:
        return alembic.runtime.migration.MigrationContext.configure(
            connection
        ).get_current_revision()


def _head(engine: sqlalchemy.Engine) -> str | None:
    return alembic.script.ScriptDirectory.from_config(
        db.alembic_config(engine)
    ).get_current_head()


class TestOpenDatabase:
    def test_happy_path(self, tmp_path: pathlib.Path) -> None:
        # Arrange
        path = tmp_path / "bonsai.db"

        # Act
        engine = db.open_database(path)

        # Assert
        assert _current_revision(engine) == _head(engine) == "0003"

    def test_upgrades_older_database(self, tmp_path: pathlib.Path) -> None:
        # Arrange
        path = tmp_path / "bonsai.db"
        engine = db.open_database(path)
        alembic.command.downgrade(db.alembic_config(engine), "base")
        engine.dispose()

        # Act
        engine = db.open_database(path)

        # Assert
        assert _current_revision(engine) == _head(engine)

    def test_upgrade_keeps_goal_text(self, tmp_path: pathlib.Path) -> None:
        # Arrange
        path = tmp_path / "bonsai.db"
        engine = db.open_database(path)
        alembic.command.downgrade(db.alembic_config(engine), "0001")
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "INSERT INTO goal (title, description, status, rank, created_at, updated_at)"
                " VALUES ('Root', 'keep me', 'todo', 0, '2026-11-22', '2026-11-22')"
            )
        engine.dispose()

        # Act
        engine = db.open_database(path)

        # Assert
        with engine.connect() as connection:
            assert (
                connection.exec_driver_sql("SELECT goal FROM branch").scalar()
                == "keep me"
            )

    def test_upgrade_renames_goal_table_to_branch(self, tmp_path: pathlib.Path) -> None:
        # Arrange: a revision-0002 database with a parent and a child
        path = tmp_path / "bonsai.db"
        engine = db.open_database(path)
        alembic.command.downgrade(db.alembic_config(engine), "0002")
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "INSERT INTO goal (id, parent_id, title, goal, status, rank, created_at, updated_at)"
                " VALUES (1, NULL, 'Root', 'keep me', 'todo', 1, '2026-11-23', '2026-11-23'),"
                " (2, 1, 'Child', '', 'todo', 0, '2026-11-23', '2026-11-23')"
            )
        engine.dispose()

        # Act
        engine = db.open_database(path)

        # Assert
        with engine.connect() as connection:
            tables = sqlalchemy.inspect(connection).get_table_names()
            rows = connection.exec_driver_sql(
                "SELECT id, parent_id, goal FROM branch ORDER BY id"
            ).all()
            targets = {
                row[2]
                for row in connection.exec_driver_sql("PRAGMA foreign_key_list(branch)")
            }
        assert "goal" not in tables
        assert [tuple(row) for row in rows] == [(1, None, "keep me"), (2, 1, "")]
        assert targets == {"branch"}

    def test_enables_wal_and_foreign_keys(self, tmp_path: pathlib.Path) -> None:
        # Arrange
        engine = db.open_database(tmp_path / "bonsai.db")

        # Act
        with engine.connect() as connection:
            journal_mode = connection.exec_driver_sql("PRAGMA journal_mode").scalar()
            foreign_keys = connection.exec_driver_sql("PRAGMA foreign_keys").scalar()

        # Assert
        assert journal_mode == "wal"
        assert foreign_keys == 1

    def test_models_match_migrations(self, tmp_path: pathlib.Path) -> None:
        # Arrange
        engine = db.open_database(tmp_path / "bonsai.db")

        # Act
        with engine.connect() as connection:
            context = alembic.runtime.migration.MigrationContext.configure(connection)
            differences = alembic.autogenerate.compare_metadata(
                context, models.Base.metadata
            )

        # Assert
        assert differences == []

    def test_concurrent_opens_all_succeed(self, tmp_path: pathlib.Path) -> None:
        # Arrange
        path = tmp_path / "bonsai.db"
        context = multiprocessing.get_context("spawn")

        # Act
        with concurrent.futures.ProcessPoolExecutor(4, mp_context=context) as pool:
            results = list(pool.map(_open_and_report, [path] * 4))

        # Assert
        assert results == ["ok"] * 4

    def test_batch_migration_with_child_branches(self, tmp_path: pathlib.Path) -> None:
        # Arrange: a copy of the shipped migrations plus a batch migration that rebuilds `branch`
        scripts = tmp_path / "migrations"
        shutil.copytree(
            pathlib.Path(db.__file__).parent / "migrations",
            scripts,
            ignore=shutil.ignore_patterns("__pycache__"),
        )
        engine = db.open_database(tmp_path / "bonsai.db")
        (scripts / "versions" / "test_rebuild_branch.py").write_text(
            _REBUILD_BRANCH_MIGRATION.format(down_revision=_head(engine))
        )
        with sqlalchemy.orm.Session(engine) as session:
            root = models.Branch(title="Root", rank=1)
            session.add(root)
            session.flush()
            session.add(models.Branch(parent_id=root.id, title="Child", rank=0))
            session.commit()
        config = db.alembic_config(engine)
        config.set_main_option("script_location", str(scripts))

        # Act
        alembic.command.upgrade(config, "head")

        # Assert
        assert _current_revision(engine) == "test_rebuild"
        with engine.connect() as connection:
            tables = sqlalchemy.inspect(connection).get_table_names()
            foreign_keys = connection.exec_driver_sql("PRAGMA foreign_keys").scalar()
        assert "_alembic_tmp_branch" not in tables
        assert foreign_keys == 1


def _open_and_report(path: pathlib.Path) -> str:
    try:
        db.open_database(path).dispose()
    except Exception as error:  # noqa: BLE001 -- reported back to the test as text
        return repr(error)
    return "ok"


_REBUILD_BRANCH_MIGRATION = """
from alembic import op
import sqlalchemy as sa

revision = "test_rebuild"
down_revision = "{down_revision}"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("branch", recreate="always") as batch:
        batch.alter_column("title", existing_type=sa.String(), type_=sa.Text())


def downgrade() -> None:
    pass
"""


class TestWriteSession:
    def test_happy_path(self, tmp_path: pathlib.Path) -> None:
        # Arrange
        path = tmp_path / "bonsai.db"
        engine = db.open_database(path)
        other = sqlite3.connect(path, timeout=0)

        # Act / Assert: the write lock is held from the start, before any statement
        with (
            db.write_session(engine),
            pytest.raises(sqlite3.OperationalError, match="locked"),
        ):
            other.execute("BEGIN IMMEDIATE")
        other.execute("BEGIN IMMEDIATE")
        other.rollback()
        other.close()
