import pytest
from alembic import command
from sqlalchemy import Engine, create_engine, inspect, text
from sqlalchemy.exc import ProgrammingError

from mizan.migrations.config import alembic_config


def test_upgrade_from_empty_creates_extensions_and_tables(owner_engine: Engine) -> None:
    with owner_engine.connect() as conn:
        extensions = set(conn.scalars(text("SELECT extname FROM pg_extension")))
    assert {"vector", "pg_trgm"} <= extensions
    assert {
        "orgs",
        "users",
        "sessions",
        "login_attempts",
        "audit_events",
        "error_events",
        "jobs",
    } <= set(inspect(owner_engine).get_table_names())


def test_models_and_migrations_agree(owner_url: str) -> None:
    command.check(alembic_config(owner_url))  # raises if a migration is missing


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE audit_events SET action = 'x'",
        "DELETE FROM audit_events",
        "TRUNCATE audit_events",
        "UPDATE users SET role = 'admin'",
        "DELETE FROM users",
        "UPDATE error_events SET error_type = 'x'",
        "DELETE FROM error_events",
        "TRUNCATE error_events",
        "DELETE FROM jobs",
        "TRUNCATE jobs",
        "DROP TABLE error_events",
        "CREATE TABLE sneaky (id int)",
    ],
)
def test_app_role_cannot_rewrite_history_or_change_tables(app_url: str, statement: str) -> None:
    engine = create_engine(app_url)
    with engine.connect() as conn, pytest.raises(ProgrammingError, match=r"permission|must be own"):
        conn.execute(text(statement))
    engine.dispose()
