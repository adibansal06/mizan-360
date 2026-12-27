from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from mizan.config import Settings
from mizan.seed import seed
from tests.conftest import log_in

DEMO_PASSWORD = "a-long-demo-password"


@pytest.fixture
def empty_tables(owner_engine: Engine) -> None:
    with owner_engine.begin() as conn:
        conn.execute(text("TRUNCATE orgs, users, sessions, login_attempts, audit_events CASCADE"))


@pytest.mark.usefixtures("empty_tables")
def test_seed_creates_both_clients_and_can_run_twice(
    make_settings: Callable[..., Settings],
    app_url: str,
    client: TestClient,
    owner_engine: Engine,
) -> None:
    settings = make_settings(database_url=app_url, demo_password=DEMO_PASSWORD)
    assert seed(settings) == ["admin", "clerk", "manager", "riverbend"]
    assert seed(settings) == []
    for username in ("clerk", "manager", "admin", "riverbend"):
        log_in(client, username, DEMO_PASSWORD)
    with owner_engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM orgs")) == 2
        created = text("SELECT count(*) FROM audit_events WHERE action = 'user.created'")
        assert conn.scalar(created) == 4
        policies = text("SELECT count(*), count(DISTINCT org_id) FROM rule_configs")
        assert tuple(conn.execute(policies).one()) == (2, 2)
        clients = text("SELECT count(DISTINCT org_id) FROM audit_events")
        assert conn.scalar(clients) == 2


def test_seed_needs_a_password(make_settings: Callable[..., Settings]) -> None:
    with pytest.raises(SystemExit, match="DEMO_PASSWORD"):
        seed(make_settings(demo_password=None))


def test_public_demo_rejects_placeholder_password(make_settings: Callable[..., Settings]) -> None:
    with pytest.raises(ValueError, match="DEMO_PASSWORD"):
        make_settings(app_env="demo", demo_password="change-me-demo-password")
