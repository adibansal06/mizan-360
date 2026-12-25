import json
from collections.abc import Callable, Iterator

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import BaseModel
from sqlalchemy import Engine, create_engine, text

from mizan.config import Settings
from mizan.db import Db
from mizan.main import create_app
from mizan.models import Org


class Payload(BaseModel):
    qty: int


@pytest.fixture
def routes(app: FastAPI) -> Iterator[TestClient]:
    """The real app plus routes that misbehave on purpose."""

    @app.get("/boom/{item}")
    def boom(item: str) -> None:
        raise RuntimeError("no vendor for accounts@example-supplier.test")

    @app.get("/teapot")
    def teapot() -> None:
        raise HTTPException(status_code=409, detail="Already decided")

    @app.post("/payload")
    def payload(body: Payload) -> None:
        return None

    with TestClient(app) as client:
        yield client


def test_healthz_needs_no_database(make_settings: Callable[..., Settings]) -> None:
    with TestClient(create_app(make_settings())) as client:
        response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_readyz_ok_when_database_and_migrations_are_current(client: TestClient) -> None:
    response = client.get("/readyz")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "checks": {"database": "ok", "database_role": "ok", "migrations": "ok"},
    }


def test_readyz_503_when_database_is_unreachable(make_settings: Callable[..., Settings]) -> None:
    with TestClient(create_app(make_settings())) as client:
        response = client.get("/readyz")
    assert response.status_code == 503
    assert response.json()["checks"]["database"] == "failed"
    assert "127.0.0.1" not in response.text


def test_readyz_503_when_migrations_are_behind(client: TestClient, owner_engine: Engine) -> None:
    with owner_engine.begin() as conn:
        current = conn.scalar(text("SELECT version_num FROM alembic_version"))
        conn.execute(text("UPDATE alembic_version SET version_num = 'old'"))
    try:
        response = client.get("/readyz")
    finally:
        with owner_engine.begin() as conn:
            conn.execute(text("UPDATE alembic_version SET version_num = :v"), {"v": current})
    assert response.status_code == 503
    assert response.json()["checks"] == {
        "database": "ok",
        "database_role": "ok",
        "migrations": "failed",
    }


def test_each_response_has_its_own_request_id(client: TestClient) -> None:
    first = client.get("/healthz", headers={"X-Request-ID": "chosen-by-caller"})
    second = client.get("/healthz")
    ids = {first.headers["X-Request-ID"], second.headers["X-Request-ID"]}
    assert len(ids) == 2
    assert "chosen-by-caller" not in ids


def test_unknown_route_uses_the_error_format(client: TestClient) -> None:
    response = client.get("/nope")
    assert response.status_code == 404
    assert response.json() == {
        "error": {
            "code": "not_found",
            "message": "Not Found",
            "request_id": response.headers["X-Request-ID"],
            "details": None,
        }
    }


def test_http_exception_uses_the_error_format(routes: TestClient) -> None:
    response = routes.get("/teapot")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "conflict"
    assert response.json()["error"]["message"] == "Already decided"


def test_validation_error_names_the_field_but_not_the_value(routes: TestClient) -> None:
    response = routes.post("/payload", json={"qty": "Steel bolts"})
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "validation_error"
    assert error["details"][0]["field"] == "body.qty"
    assert "Steel bolts" not in response.text


def test_unhandled_error_is_generic_logged_and_recorded(
    routes: TestClient, owner_engine: Engine, capsys: pytest.CaptureFixture[str]
) -> None:
    response = routes.get("/boom/9876543210")
    request_id = response.headers["X-Request-ID"]

    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal_error"
    assert response.json()["error"]["request_id"] == request_id
    assert "no vendor" not in response.text  # the caller never sees internal details

    out = capsys.readouterr().out
    assert "example-supplier" not in out
    assert "9876543210" not in out
    assert any(
        line["event"] == "unhandled_error"
        and line["request_id"] == request_id
        and line["exception"]["message"] == "no vendor for [EMAIL]"
        for line in map(json.loads, out.strip().splitlines())
    )

    with owner_engine.connect() as conn:
        row = conn.execute(
            text("SELECT * FROM error_events WHERE request_id = :id"), {"id": request_id}
        ).one()
    assert (row.source, row.category, row.error_type) == ("api", "unhandled", "RuntimeError")
    assert row.route == "/boom/{item}"
    assert "no vendor" not in str(row)


def test_database_error_logs_code_and_constraint_but_no_values(
    app: FastAPI, owner_engine: Engine, capsys: pytest.CaptureFixture[str]
) -> None:
    @app.post("/duplicate")
    def duplicate(db: Db) -> None:
        db.add_all([Org(name="Steel bolts 500 pcs"), Org(name="Steel bolts 500 pcs")])
        db.commit()  # Postgres replies: "Key (name)=(Steel bolts 500 pcs) already exists."

    with TestClient(app) as client:
        response = client.post("/duplicate")
    assert response.status_code == 500

    out = capsys.readouterr().out
    assert "Steel bolts" not in out
    logged = next(
        line
        for line in map(json.loads, out.strip().splitlines())
        if line["event"] == "unhandled_error"
    )
    assert logged["exception"]["type"] == "IntegrityError"
    assert logged["exception"]["message"] == "database error 23505 (uq_orgs_name)"

    with owner_engine.connect() as conn:
        category = conn.scalar(
            text("SELECT category FROM error_events WHERE request_id = :id"),
            {"id": response.headers["X-Request-ID"]},
        )
    assert category == "database"


def test_connection_error_log_does_not_show_the_address(
    make_settings: Callable[..., Settings], capsys: pytest.CaptureFixture[str]
) -> None:
    with TestClient(create_app(make_settings())) as client:
        client.get("/readyz")
    out = capsys.readouterr().out
    assert "database error" in out
    assert "127.0.0.1" not in out


def test_error_response_still_works_when_the_database_is_down(
    make_settings: Callable[..., Settings],
) -> None:
    app = create_app(make_settings())

    @app.get("/boom")
    def boom() -> None:
        raise RuntimeError("x")

    with TestClient(app) as client:
        response = client.get("/boom")
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal_error"


def test_request_log_has_no_query_string(
    client: TestClient, capsys: pytest.CaptureFixture[str]
) -> None:
    client.get("/healthz?q=Steel-bolts")
    out = capsys.readouterr().out
    assert "Steel-bolts" not in out
    line = json.loads(out.strip().splitlines()[-1])
    assert (line["event"], line["method"], line["status"]) == ("request", "GET", 200)


def test_app_connects_as_the_limited_role(app_url: str) -> None:
    engine = create_engine(app_url)
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT current_user")) == "mizan_app"
        assert conn.scalar(text("SELECT NOT rolsuper FROM pg_roles WHERE rolname = current_user"))
    engine.dispose()
