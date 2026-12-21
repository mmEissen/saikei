import concurrent.futures
import json
import multiprocessing
import pathlib
import shutil
import sqlite3
import threading

import alembic.autogenerate
import alembic.command
import alembic.runtime.migration
import alembic.script
import pytest
import sqlalchemy
import sqlalchemy.orm

from saikei import core, db, models


def _make_project(root: pathlib.Path) -> pathlib.Path:
    database = root / ".bonsai" / "bonsai.db"
    database.parent.mkdir(parents=True)
    database.touch()
    return database.resolve()


class TestFindDatabase:
    def test_happy_path(self, tmp_path: pathlib.Path) -> None:
        expected = _make_project(tmp_path)

        actual = db.find_database(tmp_path)

        assert actual == expected

    def test_finds_project_from_nested_folder(self, tmp_path: pathlib.Path) -> None:
        expected = _make_project(tmp_path)
        nested = tmp_path / "a" / "b"
        nested.mkdir(parents=True)

        actual = db.find_database(nested)

        assert actual == expected

    def test_starts_from_folder_of_a_file(self, tmp_path: pathlib.Path) -> None:
        expected = _make_project(tmp_path)
        file = tmp_path / "a" / "notes.txt"
        file.parent.mkdir()
        file.touch()

        actual = db.find_database(file)

        assert actual == expected

    def test_skips_folder_without_database_file(self, tmp_path: pathlib.Path) -> None:
        expected = _make_project(tmp_path)
        nested = tmp_path / "a"
        (nested / ".bonsai").mkdir(parents=True)

        actual = db.find_database(nested)

        assert actual == expected

    def test_raises_when_no_project(self, tmp_path: pathlib.Path) -> None:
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
        path = tmp_path / "bonsai.db"

        engine = db.open_database(path)

        assert _current_revision(engine) == _head(engine) == "0030"

    def test_upgrades_older_database(self, tmp_path: pathlib.Path) -> None:
        path = tmp_path / "bonsai.db"
        engine = db.open_database(path)
        alembic.command.downgrade(db.alembic_config(engine), "base")
        engine.dispose()

        engine = db.open_database(path)

        assert _current_revision(engine) == _head(engine)

    def test_upgrade_keeps_goal_text(self, tmp_path: pathlib.Path) -> None:
        path = tmp_path / "bonsai.db"
        engine = db.open_database(path)
        alembic.command.downgrade(db.alembic_config(engine), "0001")
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "INSERT INTO goal (title, description, status, rank, created_at, updated_at)"
                " VALUES ('Root', 'keep me', 'todo', 0, '2026-11-22', '2026-11-22')"
            )
        engine.dispose()

        engine = db.open_database(path)

        with engine.connect() as connection:
            assert (
                connection.exec_driver_sql("SELECT goal FROM branch").scalar()
                == "keep me"
            )

    def test_upgrade_adds_empty_details(self, tmp_path: pathlib.Path) -> None:
        path = tmp_path / "bonsai.db"
        engine = db.open_database(path)
        alembic.command.downgrade(db.alembic_config(engine), "0005")
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "INSERT INTO branch (title, goal, status, rank, created_at, updated_at)"
                " VALUES ('Root', 'keep me', 'todo', 0, '2026-11-25', '2026-11-25')"
            )
        engine.dispose()

        engine = db.open_database(path)

        with engine.connect() as connection:
            row = connection.exec_driver_sql("SELECT goal, details FROM branch").one()
        assert tuple(row) == ("keep me", "")

    def test_upgrade_to_threads_keeps_history(self, tmp_path: pathlib.Path) -> None:
        path = tmp_path / "bonsai.db"
        engine = db.open_database(path)
        alembic.command.downgrade(db.alembic_config(engine), "0006")
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "INSERT INTO change (label, actor, created_at, undone, rows)"
                " VALUES ('x', 'agent', '2026-11-25', 0, '[]')"
            )

        # Up to the migration under test: 0017 clears the history.
        alembic.command.upgrade(db.alembic_config(engine), "0007")

        with engine.connect() as connection:
            assert (
                connection.exec_driver_sql("SELECT label FROM change").scalar() == "x"
            )
            assert (
                connection.exec_driver_sql("SELECT count(*) FROM thread").scalar() == 0
            )
            assert (
                connection.exec_driver_sql("SELECT count(*) FROM comment").scalar() == 0
            )

    def test_upgrade_adds_no_estimate_and_keeps_history(
        self, tmp_path: pathlib.Path
    ) -> None:
        path = tmp_path / "bonsai.db"
        engine = db.open_database(path)
        alembic.command.downgrade(db.alembic_config(engine), "0008")
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "INSERT INTO branch (title, goal, status, rank, created_at, updated_at)"
                " VALUES ('Root', '', 'todo', 0, '2026-11-25', '2026-11-25')"
            )
            connection.exec_driver_sql(
                "INSERT INTO change (label, actor, created_at, undone, rows)"
                " VALUES ('x', 'agent', '2026-11-25', 0, '[]')"
            )

        # Up to the migration under test: 0017 clears the history.
        alembic.command.upgrade(db.alembic_config(engine), "0009")

        with engine.connect() as connection:
            assert connection.exec_driver_sql("SELECT estimate FROM branch").one() == (
                None,
            )
            assert (
                connection.exec_driver_sql("SELECT label FROM change").scalar() == "x"
            )

    def test_upgrade_to_awaiting_keeps_history(self, tmp_path: pathlib.Path) -> None:
        path = tmp_path / "bonsai.db"
        engine = db.open_database(path)
        alembic.command.downgrade(db.alembic_config(engine), "0007")
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "INSERT INTO change (label, actor, created_at, undone, rows)"
                " VALUES ('x', 'agent', '2026-11-25', 0, '[]')"
            )

        # Up to the migration under test: 0017 clears the history.
        alembic.command.upgrade(db.alembic_config(engine), "0008")

        with engine.connect() as connection:
            assert (
                connection.exec_driver_sql("SELECT label FROM change").scalar() == "x"
            )
            columns = sqlalchemy.inspect(connection).get_columns("thread")
        assert "awaiting_pid" in {column["name"] for column in columns}

    def test_upgrade_from_0023_adds_document_seen(self, tmp_path: pathlib.Path) -> None:
        path = tmp_path / "bonsai.db"
        engine = db.open_database(path)
        alembic.command.downgrade(db.alembic_config(engine), "0023")
        engine.dispose()

        alembic.command.upgrade(db.alembic_config(engine), "0024")

        with engine.connect() as connection:
            columns = sqlalchemy.inspect(connection).get_columns("session_cursor")
        assert {"design_seen", "plan_seen"} <= {column["name"] for column in columns}

    def test_upgrade_from_0024_adds_owned(self, tmp_path: pathlib.Path) -> None:
        path = tmp_path / "bonsai.db"
        engine = db.open_database(path)
        alembic.command.downgrade(db.alembic_config(engine), "0024")
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "INSERT INTO branch (title, goal, details, status, rank, created_at,"
                " updated_at) VALUES ('Root', '', '', 'todo', 0, '2026-01-01',"
                " '2026-01-01')"
            )
            connection.exec_driver_sql(
                "INSERT INTO change (label, actor, rows, undone, created_at)"
                " VALUES ('x', 'agent', '[]', 0, '2026-01-01')"
            )
        engine.dispose()

        engine = db.open_database(path)

        with engine.connect() as connection:
            assert connection.exec_driver_sql("SELECT owned FROM branch").all() == [
                (0,)
            ]
            assert (
                connection.exec_driver_sql("SELECT label FROM change").scalar() == "x"
            )

    def test_upgrade_from_0025_moves_document_seen(
        self, tmp_path: pathlib.Path
    ) -> None:
        path = tmp_path / "bonsai.db"
        engine = db.open_database(path)
        alembic.command.downgrade(db.alembic_config(engine), "0025")
        with engine.begin() as connection:
            for title, session in (("Root", "NULL"), ("A", "'s'")):
                connection.exec_driver_sql(
                    "INSERT INTO branch (title, goal, details, status, rank,"
                    " created_at, updated_at, session_id) VALUES"
                    f" ('{title}', '', '', 'todo', 0, '2026-01-01', '2026-01-01',"
                    f" {session})"
                )
            connection.exec_driver_sql(
                "INSERT INTO session_cursor (session_id, change_id, comment_id,"
                " design_seen) VALUES ('s', 0, 0, 'approved')"
            )
            connection.exec_driver_sql(
                "INSERT INTO change (label, actor, rows, undone, created_at)"
                " VALUES ('x', 'agent', '[]', 0, '2026-01-01')"
            )
        engine.dispose()

        engine = db.open_database(path)

        with engine.connect() as connection:
            assert connection.exec_driver_sql(
                "SELECT session_id, branch_id, design, plan FROM document_seen"
            ).all() == [("s", 2, "approved", "")]
            assert (
                connection.exec_driver_sql("SELECT label FROM change").scalar() == "x"
            )
            assert connection.exec_driver_sql(
                "SELECT title FROM branch ORDER BY id"
            ).all() == [("Root",), ("A",)]

    def test_upgrade_from_0026_adds_agent_claim(self, tmp_path: pathlib.Path) -> None:
        path = tmp_path / "bonsai.db"
        engine = db.open_database(path)
        alembic.command.downgrade(db.alembic_config(engine), "0026")
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "INSERT INTO branch (title, goal, details, status, rank,"
                " created_at, updated_at) VALUES"
                " ('Root', '', '', 'todo', 0, '2026-01-01', '2026-01-01')"
            )
            connection.exec_driver_sql(
                "INSERT INTO change (label, actor, rows, undone, created_at)"
                " VALUES ('x', 'agent', '[]', 0, '2026-01-01')"
            )
        engine.dispose()

        engine = db.open_database(path)

        with engine.connect() as connection:
            assert connection.exec_driver_sql("SELECT * FROM agent_claim").all() == []
            assert (
                connection.exec_driver_sql("SELECT label FROM change").scalar() == "x"
            )
            assert connection.exec_driver_sql("SELECT title FROM branch").all() == [
                ("Root",)
            ]

    def test_upgrade_from_0027_drops_branch_fks(self, tmp_path: pathlib.Path) -> None:
        path = tmp_path / "bonsai.db"
        engine = db.open_database(path)
        alembic.command.downgrade(db.alembic_config(engine), "0027")
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "INSERT INTO branch (title, goal, details, status, rank,"
                " created_at, updated_at) VALUES"
                " ('Root', '', '', 'todo', 0, '2026-01-01', '2026-01-01')"
            )
            connection.exec_driver_sql(
                "INSERT INTO path_change (session_id, agent_id, branch_id, at)"
                " VALUES ('s', 'a', 1, '2026-01-01')"
            )
            connection.exec_driver_sql(
                "INSERT INTO agent_claim (session_id, agent_id, branch_id, started_at)"
                " VALUES ('s', 'a', 1, '2026-01-01')"
            )
        engine.dispose()

        engine = db.open_database(path)

        with engine.connect() as connection:
            for table in ("path_change", "agent_claim"):
                assert (
                    connection.exec_driver_sql(
                        f"PRAGMA foreign_key_list({table})"
                    ).all()
                    == []
                )
                assert connection.exec_driver_sql(
                    f"SELECT session_id, agent_id, branch_id FROM {table}"
                ).all() == [("s", "a", 1)]
            assert connection.exec_driver_sql(
                "SELECT name FROM sqlite_master WHERE type = 'index'"
                " AND name IN ('ix_path_change_holder', 'ix_agent_claim_holder')"
                " ORDER BY name"
            ).all() == [("ix_agent_claim_holder",), ("ix_path_change_holder",)]

    def test_upgrade_from_0028_agent_index(self, tmp_path: pathlib.Path) -> None:
        path = tmp_path / "bonsai.db"
        engine = db.open_database(path)
        alembic.command.downgrade(db.alembic_config(engine), "0028")
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "INSERT INTO branch (title, goal, details, status, rank,"
                " created_at, updated_at) VALUES"
                " ('Root', '', '', 'todo', 0, '2026-01-01', '2026-01-01')"
            )
            connection.exec_driver_sql(
                "INSERT INTO work_span (branch_id, session_id, agent_id, started_at,"
                " ended_at, confirmed, output_tokens) VALUES"
                " (1, 's', 'a', '2026-01-01', '2026-01-01', 1, 5)"
            )
        engine.dispose()

        engine = db.open_database(path)

        with engine.connect() as connection:
            assert connection.exec_driver_sql(
                "SELECT name FROM pragma_index_info('ix_work_span_agent') ORDER BY seqno"
            ).all() == [("session_id",), ("agent_id",), ("branch_id",)]
            assert connection.exec_driver_sql(
                "SELECT branch_id, session_id, agent_id, output_tokens FROM work_span"
            ).all() == [(1, "s", "a", 5)]

    def test_downgrade_to_0028_merges_agent_spans(self, tmp_path: pathlib.Path) -> None:
        engine = db.open_database(tmp_path / "bonsai.db")
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "INSERT INTO branch (title, goal, details, status, rank,"
                " created_at, updated_at) VALUES"
                " ('Root', '', '', 'todo', 0, '2026-01-01', '2026-01-01'),"
                " ('A', '', '', 'todo', 1, '2026-01-01', '2026-01-01')"
            )
            connection.exec_driver_sql(
                "INSERT INTO work_span (branch_id, session_id, agent_id, started_at,"
                " ended_at, confirmed, output_tokens) VALUES"
                " (1, 's', 'a', '2026-01-01', '2026-01-01', 1, 5),"
                " (2, 's', 'a', '2026-01-01', '2026-01-01', 1, 7),"
                " (2, 's', 'b', '2026-01-01', '2026-01-01', 1, 1)"
            )

        alembic.command.downgrade(db.alembic_config(engine), "0028")

        with engine.connect() as connection:
            assert connection.exec_driver_sql(
                "SELECT branch_id, agent_id, output_tokens FROM work_span ORDER BY id"
            ).all() == [(1, "a", 12), (2, "b", 1)]

    def test_upgrade_from_0028_marks_paths_taken(self, tmp_path: pathlib.Path) -> None:
        path = tmp_path / "bonsai.db"
        engine = db.open_database(path)
        alembic.command.downgrade(db.alembic_config(engine), "0028")
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "INSERT INTO path_change (session_id, agent_id, branch_id, at)"
                " VALUES ('s', NULL, 1, '2026-01-01')"
            )
        engine.dispose()

        engine = db.open_database(path)

        with engine.connect() as connection:
            assert connection.exec_driver_sql(
                "SELECT session_id, branch_id, taken FROM path_change"
            ).all() == [("s", 1, 1)]

    def test_upgrade_adds_null_token_counts(self, tmp_path: pathlib.Path) -> None:
        path = tmp_path / "bonsai.db"
        engine = db.open_database(path)
        alembic.command.downgrade(db.alembic_config(engine), "0011")
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "INSERT INTO branch (title, goal, status, rank, created_at, updated_at)"
                " VALUES ('Root', '', 'todo', 0, '2026-11-25', '2026-11-25')"
            )
            connection.exec_driver_sql(
                "INSERT INTO work_span (branch_id, session_id, started_at, confirmed)"
                " VALUES (1, 's', '2026-11-25', 1)"
            )
            connection.exec_driver_sql(
                "INSERT INTO change (label, actor, created_at, undone, rows)"
                " VALUES ('x', 'agent', '2026-11-25', 0, '[]')"
            )

        # Up to the migration under test: 0017 clears the history.
        alembic.command.upgrade(db.alembic_config(engine), "0012")

        with engine.connect() as connection:
            assert connection.exec_driver_sql(
                "SELECT input_tokens, cache_creation_tokens, cache_read_tokens,"
                " output_tokens FROM work_span"
            ).one() == (None, None, None, None)
            assert (
                connection.exec_driver_sql("SELECT label FROM change").scalar() == "x"
            )

    def test_upgrade_adds_null_cost(self, tmp_path: pathlib.Path) -> None:
        path = tmp_path / "bonsai.db"
        engine = db.open_database(path)
        alembic.command.downgrade(db.alembic_config(engine), "0012")
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "INSERT INTO branch (title, goal, status, rank, created_at, updated_at)"
                " VALUES ('Root', '', 'todo', 0, '2026-11-25', '2026-11-25')"
            )
            connection.exec_driver_sql(
                "INSERT INTO work_span (branch_id, session_id, started_at, confirmed,"
                " output_tokens) VALUES (1, 's', '2026-11-25', 1, 5)"
            )
            connection.exec_driver_sql(
                "INSERT INTO change (label, actor, created_at, undone, rows)"
                " VALUES ('x', 'agent', '2026-11-25', 0, '[]')"
            )

        # Up to the migration under test: 0017 clears the history.
        alembic.command.upgrade(db.alembic_config(engine), "0013")

        with engine.connect() as connection:
            assert connection.exec_driver_sql(
                "SELECT output_tokens, cost FROM work_span"
            ).one() == (5, None)
            assert (
                connection.exec_driver_sql("SELECT label FROM change").scalar() == "x"
            )

    def test_upgrade_renames_goal_table_to_branch(self, tmp_path: pathlib.Path) -> None:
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

        engine = db.open_database(path)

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

    def test_creates_change_table(self, tmp_path: pathlib.Path) -> None:
        engine = db.open_database(tmp_path / "bonsai.db")

        with engine.connect() as connection:
            columns = {
                column["name"]
                for column in sqlalchemy.inspect(connection).get_columns("change")
            }

        assert columns == {"id", "label", "actor", "created_at", "undone", "rows"}

    def test_branch_ids_are_not_reused(self, tmp_path: pathlib.Path) -> None:
        engine = db.open_database(tmp_path / "bonsai.db")

        assert _insert_delete_insert(engine) == (1, 2)

    def test_upgrade_from_0003_keeps_branches_and_stops_id_reuse(
        self, tmp_path: pathlib.Path
    ) -> None:
        path = tmp_path / "bonsai.db"
        engine = db.open_database(path)
        alembic.command.downgrade(db.alembic_config(engine), "0003")
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "INSERT INTO branch (id, parent_id, title, goal, status, rank, created_at, updated_at)"
                " VALUES (1, NULL, 'Root', 'keep me', 'todo', 1, '2026-11-24', '2026-11-24'),"
                " (2, 1, 'Child', '', 'doing', 0, '2026-11-24', '2026-11-24')"
            )
        engine.dispose()

        engine = db.open_database(path)

        with engine.begin() as connection:
            rows = connection.exec_driver_sql(
                "SELECT id, parent_id, goal, status FROM branch ORDER BY id"
            ).all()
            connection.exec_driver_sql("DELETE FROM branch WHERE id = 2")
            connection.exec_driver_sql(
                "INSERT INTO branch (parent_id, title, goal, status, rank, created_at, updated_at)"
                " VALUES (1, 'New', '', 'todo', 0, '2026-11-24', '2026-11-24')"
            )
            new_id = connection.exec_driver_sql("SELECT max(id) FROM branch").scalar()
            targets = {
                row[2]
                for row in connection.exec_driver_sql("PRAGMA foreign_key_list(branch)")
            }
        assert [tuple(row) for row in rows] == [
            (1, None, "keep me", "todo"),
            (2, 1, "", "doing"),
        ]
        assert new_id == 3
        assert targets == {"branch"}

    def test_downgrade_to_0003_drops_change_table(self, tmp_path: pathlib.Path) -> None:
        engine = db.open_database(tmp_path / "bonsai.db")

        alembic.command.downgrade(db.alembic_config(engine), "0003")

        with engine.connect() as connection:
            tables = sqlalchemy.inspect(connection).get_table_names()
        assert "change" not in tables
        assert "branch" in tables

    def test_enables_wal_and_foreign_keys(self, tmp_path: pathlib.Path) -> None:
        engine = db.open_database(tmp_path / "bonsai.db")

        with engine.connect() as connection:
            journal_mode = connection.exec_driver_sql("PRAGMA journal_mode").scalar()
            foreign_keys = connection.exec_driver_sql("PRAGMA foreign_keys").scalar()

        assert journal_mode == "wal"
        assert foreign_keys == 1

    def test_models_match_migrations(self, tmp_path: pathlib.Path) -> None:
        engine = db.open_database(tmp_path / "bonsai.db")

        with engine.connect() as connection:
            context = alembic.runtime.migration.MigrationContext.configure(connection)
            differences = alembic.autogenerate.compare_metadata(
                context, models.Base.metadata
            )

        assert differences == []

    def test_concurrent_opens_all_succeed(self, tmp_path: pathlib.Path) -> None:
        path = tmp_path / "bonsai.db"
        context = multiprocessing.get_context("spawn")

        with concurrent.futures.ProcessPoolExecutor(4, mp_context=context) as pool:
            results = list(pool.map(_open_and_report, [path] * 4))

        assert results == ["ok"] * 4

    def test_batch_migration_with_child_branches(self, tmp_path: pathlib.Path) -> None:
        # a copy of the shipped migrations plus a batch migration that rebuilds `branch`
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

        alembic.command.upgrade(config, "head")

        assert _current_revision(engine) == "test_rebuild"
        with engine.connect() as connection:
            tables = sqlalchemy.inspect(connection).get_table_names()
            foreign_keys = connection.exec_driver_sql("PRAGMA foreign_keys").scalar()
        assert "_alembic_tmp_branch" not in tables
        assert foreign_keys == 1


def _insert_delete_insert(engine: sqlalchemy.Engine) -> tuple[int, int]:
    """Insert a branch, delete it, insert another; return both ids."""
    ids: list[int] = []
    for title in ("First", "Second"):
        with sqlalchemy.orm.Session(engine) as session:
            branch = models.Branch(title=title, rank=0)
            session.add(branch)
            session.commit()
            ids.append(branch.id)
        if title == "First":
            with engine.begin() as connection:
                connection.exec_driver_sql("DELETE FROM branch")
    return ids[0], ids[1]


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


class TestLockedSession:
    def test_happy_path(self, tmp_path: pathlib.Path) -> None:
        path = tmp_path / "bonsai.db"
        engine = db.open_database(path)
        other = sqlite3.connect(path, timeout=0)

        # the write lock is held from the start, before any statement
        with (
            db.locked_session(engine),
            pytest.raises(sqlite3.OperationalError, match="locked"),
        ):
            other.execute("BEGIN IMMEDIATE")
        other.execute("BEGIN IMMEDIATE")
        other.rollback()
        other.close()


class TestCompostMigration:
    """0005: the compost holds only to-do branches."""

    @staticmethod
    def _at_0004(path: pathlib.Path) -> sqlalchemy.Engine:
        engine = sqlalchemy.create_engine(f"sqlite:///{path}")
        alembic.command.upgrade(db.alembic_config(engine), "0004")
        return engine

    @staticmethod
    def _seed(engine: sqlalchemy.Engine, pruned_status: str) -> None:
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "INSERT INTO branch (id, parent_id, title, goal, status, rank, pruned_at,"
                " created_at, updated_at) VALUES"
                " (1, NULL, 'Root', '', 'doing', 3, NULL, '2026-01-01', '2026-01-01'),"
                " (2, 1, 'A', '', ?, 2, '2026-01-02', '2026-01-01', '2026-01-01'),"
                " (3, 2, 'C', '', 'doing', 1, NULL, '2026-01-01', '2026-01-01'),"
                " (4, 1, 'B', '', 'done', 0, NULL, '2026-01-01', '2026-01-01')",
                (pruned_status,),
            )
            connection.exec_driver_sql(
                "INSERT INTO change (label, actor, created_at, undone, rows)"
                " VALUES ('x', 'user', '2026-01-01', 0, '[]')"
            )

    @staticmethod
    def _state(engine: sqlalchemy.Engine) -> tuple[dict[str, str], int]:
        with engine.connect() as connection:
            statuses = dict(
                connection.exec_driver_sql("SELECT title, status FROM branch").all()
            )
            changes = connection.exec_driver_sql("SELECT count(*) FROM change").scalar()
        return statuses, int(changes or 0)

    def test_sets_compost_to_todo(self, tmp_path: pathlib.Path) -> None:
        engine = self._at_0004(tmp_path / "bonsai.db")
        self._seed(engine, "done")

        alembic.command.upgrade(db.alembic_config(engine), "0005")

        statuses, changes = self._state(engine)
        assert statuses == {"Root": "doing", "A": "todo", "C": "todo", "B": "done"}
        assert changes == 0

    def test_keeps_history_when_nothing_changes(self, tmp_path: pathlib.Path) -> None:
        engine = self._at_0004(tmp_path / "bonsai.db")
        self._seed(engine, "todo")
        with engine.begin() as connection:
            connection.exec_driver_sql("UPDATE branch SET status='todo' WHERE id=3")

        alembic.command.upgrade(db.alembic_config(engine), "0005")

        statuses, changes = self._state(engine)
        assert statuses == {"Root": "doing", "A": "todo", "C": "todo", "B": "done"}
        assert changes == 1

    def test_drops_redo_entries(self, tmp_path: pathlib.Path) -> None:
        # An undone 0.2 prune of a subtree with a done branch must not be redoable: it
        # would put a done branch into the compost.
        engine = self._at_0004(tmp_path / "bonsai.db")
        self._seed(engine, "todo")
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "UPDATE branch SET pruned_at=NULL, status='todo'"
            )
            connection.exec_driver_sql(
                "INSERT INTO change (label, actor, created_at, undone, rows)"
                " VALUES ('prune #2', 'user', '2026-01-02', 1, '[]')"
            )

        alembic.command.upgrade(db.alembic_config(engine), "0005")

        with engine.connect() as connection:
            labels = (
                connection.exec_driver_sql("SELECT label FROM change").scalars().all()
            )
        assert labels == ["x"]


def _title(engine: sqlalchemy.Engine, branch_id: int) -> str:
    with sqlalchemy.orm.Session(engine) as session:
        branch = session.get(models.Branch, branch_id)
        assert branch is not None
        return branch.title


def _change_count(engine: sqlalchemy.Engine) -> int:
    with sqlalchemy.orm.Session(engine) as session:
        return (
            session.scalar(
                sqlalchemy.select(sqlalchemy.func.count()).select_from(models.Change)
            )
            or 0
        )


class TestBatch:
    def test_inner_writes_join(self, database: pathlib.Path) -> None:
        engine = db.open_database(database)
        changes = _change_count(engine)

        with db.batch(engine, "x") as session:
            core.edit_title(engine, 2, "X")
            core.edit_title(engine, 3, "Y")
            session.commit()

        assert (_title(engine, 2), _title(engine, 3)) == ("X", "Y")
        assert _change_count(engine) == changes + 1
        with sqlalchemy.orm.Session(engine) as session:
            latest = session.scalars(
                sqlalchemy.select(models.Change).order_by(models.Change.id.desc())
            ).first()
        assert latest is not None
        assert latest.label == "x"

    def test_rollback_without_commit(self, database: pathlib.Path) -> None:
        engine = db.open_database(database)

        with db.batch(engine, "x"):
            core.edit_title(engine, 2, "X")

        assert _title(engine, 2) == "A"

    def test_untracked_records_no_history(self, database: pathlib.Path) -> None:
        engine = db.open_database(database)
        changes = _change_count(engine)

        with db.batch(engine, None) as session:
            core.edit_title(engine, 2, "X")
            session.commit()

        assert _title(engine, 2) == "X"
        assert _change_count(engine) == changes

    def test_other_threads_not_joined(self, database: pathlib.Path) -> None:
        engine = db.open_database(database)
        finished: list[str] = []

        def other() -> None:
            core.edit_goal(engine, 3, "g")
            finished.append("other")

        with db.batch(engine, "x") as session:
            core.edit_title(engine, 2, "X")
            thread = threading.Thread(target=other)
            thread.start()
            thread.join(timeout=0.3)
            finished.append("batch")
            session.commit()
        thread.join(timeout=5)

        assert finished == ["batch", "other"]


class TestDraftProposalsMigration:
    def test_0017_converts_proposal(self, tmp_path: pathlib.Path) -> None:
        engine = sqlalchemy.create_engine(f"sqlite:///{tmp_path / 'x.db'}")
        alembic.command.upgrade(db.alembic_config(engine), "0016")
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "INSERT INTO change (label, actor, created_at, undone, rows) "
                "VALUES ('x', 'agent', '2026-11-28', 0, '[]')"
            )
            connection.execute(
                sqlalchemy.text(
                    "INSERT INTO proposal (operation, arguments, summary, fingerprint, "
                    "status, reason, output, waiting_pid, created_at) VALUES "
                    "('edit_goal', :arguments, 'Set goal of #2: g', 'f', 'accepted', "
                    "'', '', NULL, '2026-11-28')"
                ),
                {"arguments": json.dumps({"branch_id": 2, "goal": "g"})},
            )

        alembic.command.upgrade(db.alembic_config(engine), "head")

        with engine.connect() as connection:
            row = connection.exec_driver_sql(
                "SELECT operations, summaries, status FROM proposal"
            ).one()
            changes = connection.exec_driver_sql("SELECT count(*) FROM change").scalar()
        assert json.loads(row[0]) == [
            {"operation": "edit_goal", "arguments": {"branch_id": 2, "goal": "g"}}
        ]
        assert json.loads(row[1]) == ["Set goal of #2: g"]
        assert row[2] == "accepted"
        assert changes == 0


def test_proposal_ids_never_reused(tmp_path: pathlib.Path) -> None:
    engine = db.open_database(tmp_path / "x.db")

    with engine.connect() as connection:
        sql = connection.exec_driver_sql(
            "SELECT sql FROM sqlite_master WHERE name = 'proposal'"
        ).scalar_one()

    assert "AUTOINCREMENT" in sql


class TestNoChangesStateMigration:
    """0030: a document sent back for changes waits for approval again."""

    @staticmethod
    def _at_0029(path: pathlib.Path, state: str) -> sqlalchemy.Engine:
        engine = sqlalchemy.create_engine(f"sqlite:///{path}")
        alembic.command.upgrade(db.alembic_config(engine), "0029")
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "INSERT INTO branch (id, parent_id, title, goal, details, status, rank,"
                " created_at, updated_at, design_path, design_state, plan_path,"
                " plan_state) VALUES (1, NULL, 'Root', '', '', 'doing', 0, '2026-01-01',"
                f" '2026-01-01', 'd.md', '{state}', 'p.md', '{state}')"
            )
            connection.exec_driver_sql(
                "INSERT INTO change (label, actor, created_at, undone, rows)"
                " VALUES ('x', 'user', '2026-01-01', 0, '[]')"
            )
        return engine

    @staticmethod
    def _state(engine: sqlalchemy.Engine) -> tuple[tuple[object, ...], int]:
        with engine.connect() as connection:
            states = connection.exec_driver_sql(
                "SELECT design_state, plan_state FROM branch"
            ).one()
            changes = connection.exec_driver_sql("SELECT count(*) FROM change").scalar()
        return tuple(states), int(changes or 0)

    def test_changes_become_waiting_and_clear_history(
        self, tmp_path: pathlib.Path
    ) -> None:
        engine = self._at_0029(tmp_path / "bonsai.db", "changes")

        alembic.command.upgrade(db.alembic_config(engine), "0030")

        assert self._state(engine) == (("waiting", "waiting"), 0)

    def test_keeps_history_when_nothing_changes(self, tmp_path: pathlib.Path) -> None:
        engine = self._at_0029(tmp_path / "bonsai.db", "approved")

        alembic.command.upgrade(db.alembic_config(engine), "0030")

        assert self._state(engine) == (("approved", "approved"), 1)


class TestNoTiesMigration:
    """0019: every branch has its own rank."""

    def test_splits_ties_and_clears_history(self, tmp_path: pathlib.Path) -> None:
        engine = sqlalchemy.create_engine(f"sqlite:///{tmp_path / 'bonsai.db'}")
        alembic.command.upgrade(db.alembic_config(engine), "0018")
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "INSERT INTO branch (id, parent_id, title, goal, details, status, rank,"
                " created_at, updated_at) VALUES"
                " (1, NULL, 'Root', '', '', 'doing', 0, '2026-01-01', '2026-01-01'),"
                " (2, 1, 'A', '', '', 'todo', -1, '2026-01-01', '2026-01-01'),"
                " (3, 1, 'B', '', '', 'todo', -1, '2026-01-01', '2026-01-01'),"
                " (4, 2, 'C', '', '', 'todo', -2, '2026-01-01', '2026-01-01')"
            )
            connection.exec_driver_sql(
                "INSERT INTO change (label, actor, created_at, undone, rows)"
                " VALUES ('x', 'user', '2026-01-01', 0, '[]')"
            )

        alembic.command.upgrade(db.alembic_config(engine), "0019")

        with engine.connect() as connection:
            ranks = connection.exec_driver_sql(
                "SELECT id, rank FROM branch ORDER BY rank"
            ).all()
            changes = connection.exec_driver_sql("SELECT count(*) FROM change").scalar()
        assert [branch_id for branch_id, _ in ranks] == [4, 2, 3, 1]
        assert len({rank for _, rank in ranks}) == 4
        assert changes == 0
