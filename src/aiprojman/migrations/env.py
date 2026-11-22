"""Alembic environment. Run through ``db.open_database`` / ``db.alembic_config``, never via an ini file."""

import sqlalchemy
from alembic import context

from aiprojman import models

engine = context.config.attributes["engine"]
assert isinstance(engine, sqlalchemy.Engine), "pass the engine via db.alembic_config"

with engine.connect() as connection:
    context.configure(
        connection=connection,
        target_metadata=models.Base.metadata,
        render_as_batch=True,  # SQLite cannot ALTER most column properties in place
    )
    with context.begin_transaction():
        context.run_migrations()
