import concurrent.futures
import multiprocessing
import pathlib

import alembic.command
import pytest
import sqlalchemy
import sqlalchemy.orm

import aiprojman
from aiprojman import core, db, models


class TestVersion:
    def test_happy_path(self) -> None:
        # Arrange
        expected = aiprojman.__version__

        # Act
        actual = core.version()

        # Assert
        assert actual == expected


class TestIsLocalHost:
    @pytest.mark.parametrize(
        "host",
        [
            pytest.param("127.0.0.1", id="ipv4_loopback"),
            pytest.param("localhost", id="localhost"),
            pytest.param("::1", id="ipv6_loopback"),
        ],
    )
    def test_happy_path(self, host: str) -> None:
        # Arrange / Act
        actual = core.is_local_host(host)

        # Assert
        assert actual is True

    @pytest.mark.parametrize(
        "host",
        [
            pytest.param("0.0.0.0", id="all_interfaces"),
            pytest.param("192.168.1.10", id="lan_address"),
        ],
    )
    def test_false_for_network_hosts(self, host: str) -> None:
        # Arrange / Act
        actual = core.is_local_host(host)

        # Assert
        assert actual is False


def _goals(engine: sqlalchemy.Engine) -> list[models.Goal]:
    with sqlalchemy.orm.Session(engine, expire_on_commit=False) as session:
        return list(session.scalars(sqlalchemy.select(models.Goal)))


class TestInitProject:
    def test_happy_path(self, tmp_path: pathlib.Path) -> None:
        # Arrange
        expected = tmp_path / ".aiprojman" / "aiprojman.db"

        # Act
        actual = core.init_project(tmp_path, "AiProjMan", "Build a tool")

        # Assert
        assert actual == expected
        assert actual.is_file()
        assert (tmp_path / ".aiprojman" / ".gitignore").read_text() == "*\n"
        [root] = _goals(db.open_database(actual))
        assert root.title == "AiProjMan"
        assert root.description == "Build a tool"
        assert root.parent_id is None
        assert root.rank == 0
        assert root.status is models.Status.TODO

    def test_refuses_existing_project(self, tmp_path: pathlib.Path) -> None:
        # Arrange
        database = core.init_project(tmp_path, "First")
        before = database.read_bytes()

        # Act / Assert
        with pytest.raises(core.ProjectExistsError):
            core.init_project(tmp_path, "Second")
        assert database.read_bytes() == before

    def test_allows_project_inside_another(self, tmp_path: pathlib.Path) -> None:
        # Arrange
        inner = tmp_path / "sub"
        inner.mkdir()
        outer_database = core.init_project(tmp_path, "Outer")

        # Act
        inner_database = core.init_project(inner, "Inner")

        # Assert
        assert outer_database.is_file()
        assert inner_database.is_file()

    def test_completes_leftover_folder(self, tmp_path: pathlib.Path) -> None:
        # Arrange
        (tmp_path / ".aiprojman").mkdir()

        # Act
        database = core.init_project(tmp_path, "Project")

        # Assert
        assert database.is_file()
        assert (tmp_path / ".aiprojman" / ".gitignore").is_file()

    def test_failed_init_leaves_no_project(
        self, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Arrange
        def fail(*_args: object, **_kwargs: object) -> None:
            raise RuntimeError("migration failed")

        with monkeypatch.context() as patch:
            patch.setattr(alembic.command, "upgrade", fail)
            with pytest.raises(RuntimeError):
                core.init_project(tmp_path, "First")

        # Act
        database = core.init_project(tmp_path, "Second")

        # Assert
        assert [goal.title for goal in _goals(db.open_database(database))] == ["Second"]
        assert not [p for p in database.parent.iterdir() if ".init-" in p.name]

    def test_parallel_inits_create_one_root_goal(self, tmp_path: pathlib.Path) -> None:
        # Arrange
        context = multiprocessing.get_context("spawn")

        # Act
        with concurrent.futures.ProcessPoolExecutor(4, mp_context=context) as pool:
            results = list(pool.map(_init_and_report, [tmp_path] * 4))

        # Assert
        assert sorted(results) == ["exists", "exists", "exists", "ok"]
        assert len(_goals(core.open_project(tmp_path))) == 1


class TestOpenProject:
    def test_happy_path(self, tmp_path: pathlib.Path) -> None:
        # Arrange
        core.init_project(tmp_path, "Project")
        nested = tmp_path / "a" / "b"
        nested.mkdir(parents=True)

        # Act
        engine = core.open_project(nested)

        # Assert
        assert [goal.title for goal in _goals(engine)] == ["Project"]

    def test_raises_outside_project(self, tmp_path: pathlib.Path) -> None:
        # Arrange / Act / Assert
        with pytest.raises(db.ProjectNotFoundError):
            core.open_project(tmp_path)


def _init_and_report(folder: pathlib.Path) -> str:
    try:
        core.init_project(folder, f"Project {folder}")
    except core.ProjectExistsError:
        return "exists"
    return "ok"
