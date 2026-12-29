from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from mizan.config import Settings
from mizan.seed import CLIENTS, seed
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
    assert seed(settings) == ["admin", "clerk", "manager", "manager2", "riverbend"]
    assert seed(settings) == []
    for username in ("clerk", "manager", "manager2", "admin", "riverbend"):
        log_in(client, username, DEMO_PASSWORD)
    with owner_engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM orgs")) == 2
        created = text("SELECT count(*) FROM audit_events WHERE action = 'user.created'")
        assert conn.scalar(created) == 5
        policies = text("SELECT count(*), count(DISTINCT org_id) FROM rule_configs")
        assert tuple(conn.execute(policies).one()) == (2, 2)
        clients = text("SELECT count(DISTINCT org_id) FROM audit_events")
        assert conn.scalar(clients) == 2


@pytest.mark.usefixtures("empty_tables")
def test_seed_adds_the_second_manager_to_a_database_that_has_the_others(
    make_settings: Callable[..., Settings], app_url: str, client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    settings = make_settings(database_url=app_url, demo_password=DEMO_PASSWORD)
    with monkeypatch.context() as before:
        old = {org: [u for u in users if u[0] != "manager2"] for org, users in CLIENTS.items()}
        before.setattr("mizan.seed.CLIENTS", old)
        assert "manager2" not in seed(settings)
    assert seed(settings) == ["manager2"]
    log_in(client, "manager2", DEMO_PASSWORD)


def test_seed_needs_a_password(make_settings: Callable[..., Settings]) -> None:
    with pytest.raises(SystemExit, match="DEMO_PASSWORD"):
        seed(make_settings(demo_password=None))


def test_public_demo_rejects_placeholder_password(make_settings: Callable[..., Settings]) -> None:
    with pytest.raises(ValueError, match="DEMO_PASSWORD"):
        make_settings(app_env="demo", demo_password="change-me-demo-password")
