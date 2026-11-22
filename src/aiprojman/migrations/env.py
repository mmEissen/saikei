"""Alembic environment. Run through ``db.open_database`` / ``db.alembic_config``, never via an ini file."""

import sqlalchemy
from alembic import context

from aiprojman import models

engine = context.config.attributes["engine"]
assert isinstance(engine, sqlalchemy.Engine), "pass the engine via db.alembic_config"

with engine.connect() as connection:
    # Batch mode rebuilds tables (copy, drop, rename); with foreign keys on, dropping a
    # table that child rows point at fails. The pragma only takes effect outside a transaction.
    connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
    try:
        # Take the write lock before reading the schema version: a second process opening
        # the same file waits (busy_timeout), then finds the database already upgraded.
        # The migrations run inside this one transaction, so a failure leaves nothing behind.
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        context.configure(
            connection=connection,
            target_metadata=models.Base.metadata,
            render_as_batch=True,  # SQLite cannot ALTER most column properties in place
        )
        context.run_migrations()
        violations = connection.exec_driver_sql("PRAGMA foreign_key_check").fetchall()
        if violations:
            raise RuntimeError(f"migration left broken foreign keys: {violations}")
        connection.commit()
    finally:
        connection.rollback()
        connection.exec_driver_sql("PRAGMA foreign_keys=ON")
