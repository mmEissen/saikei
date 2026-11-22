import pathlib

import alembic.autogenerate
import alembic.command
import alembic.runtime.migration
import alembic.script
import pytest
import sqlalchemy

from aiprojman import db, models


def _make_project(root: pathlib.Path) -> pathlib.Path:
    database = root / ".aiprojman" / "aiprojman.db"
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
        (nested / ".aiprojman").mkdir(parents=True)

        # Act
        actual = db.find_database(nested)

        # Assert
        assert actual == expected

    def test_raises_when_no_project(self, tmp_path: pathlib.Path) -> None:
        # Arrange / Act / Assert
        with pytest.raises(db.ProjectNotFoundError, match="no aiprojman project found"):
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
        path = tmp_path / "aiprojman.db"

        # Act
        engine = db.open_database(path)

        # Assert
        assert _current_revision(engine) == _head(engine) == "0001"

    def test_upgrades_older_database(self, tmp_path: pathlib.Path) -> None:
        # Arrange
        path = tmp_path / "aiprojman.db"
        engine = db.open_database(path)
        alembic.command.downgrade(db.alembic_config(engine), "base")
        engine.dispose()

        # Act
        engine = db.open_database(path)

        # Assert
        assert _current_revision(engine) == _head(engine)

    def test_enables_wal_and_foreign_keys(self, tmp_path: pathlib.Path) -> None:
        # Arrange
        engine = db.open_database(tmp_path / "aiprojman.db")

        # Act
        with engine.connect() as connection:
            journal_mode = connection.exec_driver_sql("PRAGMA journal_mode").scalar()
            foreign_keys = connection.exec_driver_sql("PRAGMA foreign_keys").scalar()

        # Assert
        assert journal_mode == "wal"
        assert foreign_keys == 1

    def test_models_match_migrations(self, tmp_path: pathlib.Path) -> None:
        # Arrange
        engine = db.open_database(tmp_path / "aiprojman.db")

        # Act
        with engine.connect() as connection:
            context = alembic.runtime.migration.MigrationContext.configure(connection)
            differences = alembic.autogenerate.compare_metadata(
                context, models.Base.metadata
            )

        # Assert
        assert differences == []
