"""Shared fixtures. Tests run against a real Postgres (see docker-compose.yml)."""

import os
from collections.abc import Callable, Iterable, Iterator
from uuid import UUID, uuid4

import pytest
from alembic import command
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, make_url, text
from sqlalchemy.orm import Session

from mizan import auth
from mizan.auth import ClientApp
from mizan.config import Settings
from mizan.db import make_engine
from mizan.main import create_app
from mizan.migrations.config import alembic_config
from mizan.models import Org, User
from mizan.policy import CLIENT_APP_PERMISSIONS, Permission, Role
from mizan.security import hash_password

OWNER_URL = os.environ.get(
    "TEST_OWNER_DATABASE_URL", "postgresql+psycopg://mizan:mizan@127.0.0.1:5433/mizan"
)
PASSWORD = "correct horse battery"
PASSWORD_HASH = hash_password(PASSWORD)  # hashing is slow on purpose, so do it once
API_KEY = "key-for-tests-only"  # works only in tests that call `use_key`
TEST_ORG = UUID("00000000-0000-4000-8000-000000000001")  # exists in every `queue` test
# Dropped and recreated on every run; never the development database. Two runs at the same time need
# two names: TEST_DB_SUFFIX=_2 uses mizan_test_2.
TEST_DB = "mizan_test" + os.environ.get("TEST_DB_SUFFIX", "")
UNREACHABLE_URL = "postgresql+psycopg://nobody:nothing@127.0.0.1:1/none"


def _test_db_url(
    username: str | None = None, password: str | None = None, database: str = TEST_DB
) -> str:
    url = make_url(OWNER_URL).set(database=database, username=username, password=password)
    return url.render_as_string(hide_password=False)


def _run_as_admin(*statements: str) -> None:
    admin = create_engine(OWNER_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        for statement in statements:
            conn.execute(text(statement))
    admin.dispose()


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


@pytest.fixture
def second_database(empty_database: str) -> Iterator[str]:
    """Another empty database, for tests that upgrade step by step. Yields the owner URL."""
    name = f"{TEST_DB}_upgrade"
    drop = f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"
    _run_as_admin(drop, f"CREATE DATABASE {name}")
    yield _test_db_url(database=name)
    _run_as_admin(drop)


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
            "secret_key": "x" * 40,
            "database_url": UNREACHABLE_URL,
            **overrides,
        }
        return Settings(_env_file=None, **values)  # type: ignore[arg-type]

    return _make


@pytest.fixture
def app(make_settings: Callable[..., Settings], app_url: str) -> Iterator[FastAPI]:
    """Closes its connections itself: a TestClient that isn't entered never runs the app's own
    shutdown, and each test would leave a connection open."""
    app = create_app(make_settings(database_url=app_url))
    yield app
    app.state.engine.dispose()


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def users(owner_engine: Engine) -> dict[Role, UUID]:
    """One user per role, named after the role, in an otherwise empty database."""
    with owner_engine.begin() as conn:
        conn.execute(text("TRUNCATE orgs, users, sessions, login_attempts, audit_events CASCADE"))
    with Session(owner_engine) as session, session.begin():
        org = Org(name="Northline")
        session.add(org)
        session.flush()
        created = {
            role: User(
                org_id=org.id,
                username=role.value,
                display_name=role.value.title(),
                role=role.value,
                password_hash=PASSWORD_HASH,
            )
            for role in Role
        }
        session.add_all(created.values())
        session.flush()
        return {role: user.id for role, user in created.items()}


@pytest.fixture
def queue(
    owner_engine: Engine, make_settings: Callable[..., Settings], app_url: str
) -> Iterator[Engine]:
    """The app's own engine (limited role), with an empty job queue and one client."""
    with owner_engine.begin() as conn:
        conn.execute(text("TRUNCATE jobs, error_events, orgs CASCADE"))
        conn.execute(text("INSERT INTO orgs (id, name) VALUES (:id, 'Test')"), {"id": TEST_ORG})
    engine = make_engine(make_settings(database_url=app_url))
    yield engine
    engine.dispose()


@pytest.fixture
def use_key(monkeypatch: pytest.MonkeyPatch) -> Callable[..., ClientApp]:
    """Make API_KEY work for one client. Replaces only the key lookup."""

    def _use(org_id: UUID, scopes: Iterable[Permission] = CLIENT_APP_PERMISSIONS) -> ClientApp:
        app = ClientApp(id=uuid4(), org_id=org_id, scopes=frozenset(scopes))
        monkeypatch.setattr(auth, "find_client_app", lambda _, key: app if key == API_KEY else None)
        return app

    return _use


def as_app() -> dict[str, str]:
    return {"Authorization": f"Bearer {API_KEY}"}


def log_in(client: TestClient, username: str, password: str = PASSWORD) -> None:
    response = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text


def csrf(client: TestClient) -> dict[str, str]:
    """What the frontend does: copy the CSRF cookie into a header."""
    return {"X-CSRF-Token": client.cookies["mizan_csrf"]}
