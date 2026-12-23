"""Shared fixtures. Tests run against a real Postgres (see docker-compose.yml)."""

import os
from collections.abc import Callable, Iterator

import pytest
from alembic import command
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, make_url, text

from mizan.config import Settings
from mizan.main import create_app
from mizan.migrations.config import alembic_config

OWNER_URL = os.environ.get(
    "TEST_OWNER_DATABASE_URL", "postgresql+psycopg://mizan:mizan@127.0.0.1:5433/mizan"
)
TEST_DB = "mizan_test"  # dropped and recreated on every run; never the development database
UNREACHABLE_URL = "postgresql+psycopg://nobody:nothing@127.0.0.1:1/none"


def _test_db_url(username: str | None = None, password: str | None = None) -> str:
    url = make_url(OWNER_URL).set(database=TEST_DB, username=username, password=password)
    return url.render_as_string(hide_password=False)


@pytest.fixture(scope="session")
def empty_database() -> Iterator[str]:
    """A brand-new, empty test database. Yields the owner URL."""
    admin = create_engine(OWNER_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)"))
        conn.execute(text(f"CREATE DATABASE {TEST_DB}"))
        if not conn.scalar(text("SELECT 1 FROM pg_roles WHERE rolname = 'mizan_app'")):
            conn.execute(text("CREATE ROLE mizan_app LOGIN PASSWORD 'mizan_app'"))
    admin.dispose()
    yield _test_db_url()


@pytest.fixture(scope="session")
def owner_url(empty_database: str) -> str:
    """The test database with every migration applied from empty."""
    command.upgrade(alembic_config(empty_database), "head")
    return empty_database


@pytest.fixture
def owner_engine(owner_url: str) -> Iterator[Engine]:
    engine = create_engine(owner_url)
    yield engine
    engine.dispose()


@pytest.fixture
def app_url(owner_url: str) -> str:
    return _test_db_url("mizan_app", "mizan_app")


@pytest.fixture
def make_settings() -> Callable[..., Settings]:
    """Build settings from explicit values only, never from a developer's .env file."""

    def _make(**overrides: object) -> Settings:
        values: dict[str, object] = {
            "app_env": "ci",
            "secret_key": "test-secret-key-that-is-long-enough-123",
            "database_url": UNREACHABLE_URL,
            **overrides,
        }
        return Settings(_env_file=None, **values)  # type: ignore[arg-type]

    return _make


@pytest.fixture
def app(make_settings: Callable[..., Settings], app_url: str) -> FastAPI:
    return create_app(make_settings(database_url=app_url))


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client
