"""The app refuses a database role that could skip client isolation."""

from collections.abc import Callable, Iterator
from typing import Any, cast
from uuid import UUID

import psycopg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, event, make_url, text
from sqlalchemy.engine.interfaces import DBAPIConnection
from sqlalchemy.orm import Session

from mizan import worker
from mizan.config import AiSettings, Settings
from mizan.db import (
    UnsafeDatabaseRole,
    _refuse_unsafe_role,
    check_database_role,
    make_engine,
)
from mizan.errors import record_error
from mizan.jobs import DEFAULT_LEASE, ClaimedJob
from mizan.main import create_app
from mizan.models import Job
from mizan.policy import Role
from mizan.worker import JobType, StopSignal
from tests.conftest import PASSWORD, UNREACHABLE_URL, log_in
from tests.test_jobs import add_job

MakeSettings = Callable[..., Settings]

# Each makes the role mizan_test_role unsafe in one way. mizan_test_owner owns a table.
UNSAFE = {
    "superuser": "ALTER ROLE mizan_test_role SUPERUSER",
    "bypassrls": "ALTER ROLE mizan_test_role BYPASSRLS",
    "owns a table": "ALTER TABLE owned OWNER TO mizan_test_role",
    "can switch to a table owner": "GRANT mizan_test_owner TO mizan_test_role WITH INHERIT FALSE",
    "can switch to a bypassrls role": (
        "ALTER TABLE owned OWNER TO CURRENT_USER; ALTER ROLE mizan_test_owner BYPASSRLS;"
        " GRANT mizan_test_owner TO mizan_test_role WITH INHERIT FALSE"
    ),
}


@pytest.fixture
def test_role(owner_engine: Engine, owner_url: str) -> Iterator[str]:
    """A login role that starts out safe. Yields its URL; everything is removed afterwards."""
    clean_up = "DROP TABLE IF EXISTS owned; DROP ROLE IF EXISTS mizan_test_role, mizan_test_owner"
    with owner_engine.begin() as conn:
        conn.execute(
            text(
                f"{clean_up}; CREATE ROLE mizan_test_role LOGIN PASSWORD 'x';"
                " CREATE ROLE mizan_test_owner; CREATE TABLE owned (id int);"
                " ALTER TABLE owned OWNER TO mizan_test_owner"
            )
        )
    url = make_url(owner_url).set(username="mizan_test_role", password="x")
    yield url.render_as_string(hide_password=False)
    with owner_engine.begin() as conn:
        conn.execute(text(clean_up))


def test_an_ordinary_role_is_accepted(test_role: str, make_settings: MakeSettings) -> None:
    engine = make_engine(make_settings(database_url=test_role))
    check_database_role(engine)
    engine.dispose()


@pytest.mark.parametrize("reason", UNSAFE)
def test_each_unsafe_role_is_refused(
    test_role: str, owner_engine: Engine, make_settings: MakeSettings, reason: str
) -> None:
    with owner_engine.begin() as conn:
        conn.execute(text(UNSAFE[reason]))
    engine = make_engine(make_settings(database_url=test_role))
    with pytest.raises(UnsafeDatabaseRole):
        check_database_role(engine)
    engine.dispose()


def test_the_api_starts_as_mizan_app(make_settings: MakeSettings, app_url: str) -> None:
    with TestClient(create_app(make_settings(database_url=app_url))) as client:
        assert client.get("/readyz").json()["checks"]["database_role"] == "ok"


def test_the_api_refuses_the_owner(make_settings: MakeSettings, owner_url: str) -> None:
    app = create_app(make_settings(database_url=owner_url))
    with pytest.raises(UnsafeDatabaseRole) as error, TestClient(app):
        pass
    app.state.engine.dispose()  # it never started, so it never shuts down either
    assert "postgresql" not in str(error.value)
    assert "mizan:" not in str(error.value)


def test_readyz_reports_an_unsafe_role(make_settings: MakeSettings, owner_url: str) -> None:
    app = create_app(make_settings(database_url=owner_url))
    response = TestClient(app).get("/readyz")  # startup not run
    app.state.engine.dispose()
    assert response.status_code == 503
    assert response.json()["checks"] == {
        "database": "ok",
        "database_role": "failed",
        "migrations": "unknown",  # the connection is refused before we can look
    }


def test_readyz_notices_a_role_made_unsafe_while_connected(
    test_role: str, owner_engine: Engine, make_settings: MakeSettings
) -> None:
    with TestClient(create_app(make_settings(database_url=test_role))) as client:
        assert client.get("/readyz").json()["checks"]["database_role"] == "ok"
        with owner_engine.begin() as conn:
            conn.execute(text(UNSAFE["bypassrls"]))
        response = client.get("/readyz")  # reuses the open connection
        assert response.status_code == 503
        assert response.json()["checks"]["database_role"] == "failed"


def test_the_api_starts_without_a_database(make_settings: MakeSettings) -> None:
    with TestClient(create_app(make_settings(database_url=UNREACHABLE_URL))) as client:
        assert client.get("/healthz").status_code == 200
        assert client.get("/readyz").json()["checks"]["database_role"] == "unknown"


# ---- Every new connection is checked, not only the one at startup ----


def test_an_unsafe_connection_is_closed(owner_url: str) -> None:
    """Called directly, because SQLAlchemy's pool would also close it and hide a mistake."""
    raw = psycopg.connect(owner_url.replace("+psycopg", ""))
    with pytest.raises(UnsafeDatabaseRole):
        _refuse_unsafe_role(cast(DBAPIConnection, raw), None)
    assert raw.closed


def test_the_check_leaves_no_open_transaction(make_settings: MakeSettings, app_url: str) -> None:
    engine = make_engine(make_settings(database_url=app_url))
    connection = engine.raw_connection()
    raw = connection.driver_connection
    assert isinstance(raw, psycopg.Connection)
    assert raw.info.transaction_status == psycopg.pq.TransactionStatus.IDLE
    connection.close()
    engine.dispose()


def test_recording_an_error_never_raises_even_with_an_unsafe_role(
    make_settings: MakeSettings, owner_url: str, capsys: pytest.CaptureFixture[str]
) -> None:
    app = create_app(make_settings(database_url=owner_url))  # also sets up the logs
    record_error(
        app.state.engine, RuntimeError(), source="api", request_id=None, route=None, org_id=None
    )
    app.state.engine.dispose()
    assert "error_event_not_saved" in capsys.readouterr().out


class Outage:
    """Makes an app's database unreachable until `over` is set."""

    def __init__(self, app: FastAPI, url: str) -> None:
        self.over = False
        real_port = make_url(url).port

        @event.listens_for(app.state.engine, "do_connect")
        def _(dialect: Any, record: Any, args: Any, params: dict[str, Any]) -> None:
            params["port"] = real_port if self.over else 1


def test_a_database_that_returns_with_an_unsafe_role_serves_nothing(
    make_settings: MakeSettings,
    app_url: str,
    owner_url: str,
    owner_engine: Engine,
    users: dict[Role, UUID],
) -> None:
    with TestClient(create_app(make_settings(database_url=app_url))) as safe:
        log_in(safe, "admin")
        assert "admin" in safe.get("/api/v1/users").text
        valid_session = dict(safe.cookies)
    app = create_app(make_settings(database_url=owner_url))
    outage = Outage(app, owner_url)
    with TestClient(app) as client:  # starts, because the database can't be asked
        assert client.get("/readyz").json()["checks"]["database"] == "failed"
        outage.over = True

        login = client.post("/api/v1/auth/login", json={"username": "admin", "password": PASSWORD})
        assert login.status_code == 500
        assert not login.cookies
        client.cookies.update(valid_session)
        for path in ("/api/v1/users", "/api/v1/auth/me"):
            response = client.get(path)
            assert response.status_code == 500
            assert "admin" not in response.text

        ready = client.get("/readyz")
        assert ready.status_code == 503
        assert ready.json()["checks"] == {
            "database": "ok",
            "database_role": "failed",
            "migrations": "unknown",
        }
    with owner_engine.connect() as conn:  # only the login through the safe app
        assert conn.scalar(text("SELECT count(*) FROM sessions")) == 1


def test_a_database_that_returns_with_mizan_app_recovers_without_a_restart(
    make_settings: MakeSettings, app_url: str, users: dict[Role, UUID]
) -> None:
    app = create_app(make_settings(database_url=app_url))
    outage = Outage(app, app_url)
    with TestClient(app) as client:
        assert client.get("/readyz").status_code == 503
        outage.over = True
        assert client.get("/readyz").status_code == 200
        log_in(client, "admin")
        assert "admin" in client.get("/api/v1/users").text


def handled(seen: list[str]) -> dict[str, JobType]:
    def handler(db: Session, job: ClaimedJob) -> None:
        seen.append(job.type)

    return {"extract": JobType(handler, DEFAULT_LEASE)}


def test_the_worker_refuses_the_owner_and_claims_nothing(
    queue: Engine, owner_engine: Engine
) -> None:
    job_id = add_job(queue)
    stop = StopSignal()
    with pytest.raises(UnsafeDatabaseRole):
        worker.run_forever(owner_engine, handled([]), stop, sleep=stop.request)
    with Session(owner_engine) as db:
        assert db.get_one(Job, job_id).status == "queued"


def test_the_worker_stops_if_the_role_is_unsafe_after_the_startup_check(
    queue: Engine, make_settings: MakeSettings, owner_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    add_job(queue)
    monkeypatch.setattr(worker, "check_database_role", lambda _: None)
    engine = make_engine(make_settings(database_url=owner_url))
    stop = StopSignal()
    seen: list[str] = []
    with pytest.raises(UnsafeDatabaseRole):
        worker.run_forever(engine, handled(seen), stop, sleep=stop.request)
    assert seen == []
    engine.dispose()


def _true_after(calls: int) -> Callable[[object], bool]:
    """Ends the worker loop after a few rounds, so a missing check fails instead of hanging."""
    count = 0

    def requested(_: object) -> bool:
        nonlocal count
        count += 1
        return count > calls

    return requested


def test_the_worker_process_exits_with_a_clear_message(
    make_settings: MakeSettings, owner_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(worker, "get_settings", lambda: make_settings(database_url=owner_url))
    monkeypatch.setattr(worker, "AiSettings", lambda: AiSettings(_env_file=None))
    monkeypatch.setattr("signal.signal", lambda *_: None)
    monkeypatch.setattr(worker.StopSignal, "requested", property(_true_after(1)))
    with pytest.raises(SystemExit, match="client isolation") as error:
        worker.main()
    assert "postgresql" not in str(error.value)


def test_the_worker_claims_nothing_until_the_role_is_checked(
    queue: Engine, make_settings: MakeSettings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first check can't reach the database; the worker waits and checks again."""
    down = make_engine(make_settings(database_url=UNREACHABLE_URL))
    seen: list[str] = []
    claimed_before_check: list[int] = []
    checks = 0

    def check(engine: Engine) -> None:
        nonlocal checks
        checks += 1
        claimed_before_check.append(len(seen))
        check_database_role(down if checks == 1 else engine)

    monkeypatch.setattr(worker, "check_database_role", check)
    add_job(queue, "k1")
    add_job(queue, "k2")
    stop = StopSignal()
    slept: list[float] = []

    def sleep(seconds: float) -> None:
        slept.append(seconds)
        if len(slept) == 2:
            stop.request()

    worker.run_forever(queue, handled(seen), stop, sleep=sleep)
    assert claimed_before_check == [0, 0]  # checked twice, never again once it passed
    assert seen == ["extract", "extract"]
