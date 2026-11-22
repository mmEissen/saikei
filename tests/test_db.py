import pathlib

import pytest

from aiprojman import db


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
