"""Runs migrations as the database owner (MIGRATION_DATABASE_URL), not as the app."""

from alembic import context
from sqlalchemy import create_engine

import mizan.models  # noqa: F401 - registers the tables on Base.metadata
from mizan.config import MigrationSettings
from mizan.db import Base


def run() -> None:
    url = context.config.attributes.get("url")
    if url is None:
        url = MigrationSettings().migration_database_url.get_secret_value()
    engine = create_engine(url)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=Base.metadata)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    raise SystemExit("Offline (--sql) migrations are not supported.")
run()
