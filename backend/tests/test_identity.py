"""One identity check for people and client apps (ARCHITECTURE v0.6 section B, ADR-025).

No real key exists until Day 8. `use_key` replaces only the key lookup, so the rules about headers,
cookies and CSRF tokens are the real ones.
"""

from collections.abc import Callable, Iterator
from typing import Annotated
from uuid import UUID

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from mizan.auth import ClientApp, CurrentUser, Principal, find_client_app, require
from mizan.db import Db
from mizan.models import User
from mizan.policy import Permission, Role
from tests.conftest import API_KEY, as_app, csrf, log_in
from tests.test_isolation import add_org

FOR_APPS = {Permission.UPLOAD_DOCUMENTS, Permission.READ_RECORDS, Permission.RUN_INVESTIGATION}
UseKey = Callable[..., ClientApp]


@pytest.fixture
def org_a(users: dict[Role, UUID], owner_engine: Engine) -> UUID:
    """The client that the logged-in users belong to."""
    with owner_engine.connect() as conn:
        org_id: UUID = conn.scalars(text("SELECT DISTINCT org_id FROM users")).one()
    return org_id


@pytest.fixture
def org_b(org_a: UUID, owner_engine: Engine) -> UUID:
    return add_org(owner_engine, "Client B")


@pytest.fixture
def client(app: FastAPI, org_a: UUID) -> Iterator[TestClient]:
    """The real app, plus one route per permission and a few that report who is calling."""
    for permission in Permission:
        app.add_api_route(
            f"/needs/{permission.value}",
            lambda: "ok",
            methods=["GET", "POST"],
            dependencies=[Depends(require(permission))],
        )

    @app.get("/whoami")
    def whoami(
        principal: Annotated[Principal, Depends(require(Permission.READ_RECORDS))], db: Db
    ) -> dict[str, str]:
        return {
            "kind": type(principal.caller).__name__,
            "org_id": str(principal.org_id),
            "database_org_id": str(db.scalar(text("SELECT current_setting('app.org_id', true)"))),
        }

    @app.get("/person")
    def person(user: CurrentUser) -> str:
        assert isinstance(user, User)
        return user.username

    @app.get("/boom", dependencies=[Depends(require(Permission.READ_RECORDS))])
    def boom() -> None:
        raise RuntimeError

    with TestClient(app) as test_client:
        yield test_client


def code(response: object) -> str:
    result: str = response.json()["error"]["code"]  # type: ignore[attr-defined]
    return result


# ---- Which caller is it? ----


def test_no_key_is_accepted_before_day_8(client: TestClient) -> None:
    with client.app.state.engine.connect() as conn:  # type: ignore[attr-defined]
        assert find_client_app(conn, API_KEY) is None
    response = client.get("/whoami", headers=as_app())
    assert (response.status_code, code(response)) == (401, "invalid_api_key")


def test_the_key_decides_the_client_even_with_another_clients_cookie(
    client: TestClient, org_a: UUID, org_b: UUID, use_key: UseKey
) -> None:
    use_key(org_b)
    log_in(client, "admin")
    as_user = client.get("/whoami").json()
    assert as_user == {"kind": "User", "org_id": str(org_a), "database_org_id": str(org_a)}
    by_key = client.get("/whoami", headers=as_app()).json()
    assert by_key == {"kind": "ClientApp", "org_id": str(org_b), "database_org_id": str(org_b)}


@pytest.mark.parametrize("scheme", ["Bearer", "bearer"])
def test_the_scheme_name_ignores_case(
    client: TestClient, org_b: UUID, use_key: UseKey, scheme: str
) -> None:
    use_key(org_b)
    headers = {"Authorization": f"{scheme} {API_KEY}"}
    assert client.get("/whoami", headers=headers).status_code == 200


@pytest.mark.parametrize("header", [API_KEY, f"Basic {API_KEY}", f"Bearer {API_KEY}x", ""])
def test_a_working_key_must_be_sent_as_a_bearer_token(
    client: TestClient, org_b: UUID, use_key: UseKey, header: str
) -> None:
    use_key(org_b)
    response = client.get("/whoami", headers={"Authorization": header})
    assert (response.status_code, code(response)) == (401, "invalid_api_key")


def test_only_the_cookie_needs_a_csrf_token(
    client: TestClient, org_b: UUID, use_key: UseKey
) -> None:
    use_key(org_b)
    path = "/needs/upload_documents"
    assert client.post(path, headers=as_app()).status_code == 200
    log_in(client, "clerk")
    refused = client.post(path)
    assert (refused.status_code, code(refused)) == (403, "csrf_failed")
    assert client.post(path, headers=csrf(client)).status_code == 200


# ---- What may it do? ----


@pytest.mark.parametrize("permission", Permission)
def test_an_app_can_hold_only_the_three_listed_permissions(
    client: TestClient, org_b: UUID, use_key: UseKey, permission: Permission
) -> None:
    """Loops over every permission, so a new one is human-only until it is listed."""
    use_key(org_b, scopes=Permission)  # wrongly includes the human-only ones
    response = client.post(f"/needs/{permission.value}", headers=as_app())
    if permission in FOR_APPS:
        assert response.status_code == 200
    else:
        assert (response.status_code, code(response)) == (403, "human_required")


@pytest.mark.parametrize("permission", sorted(FOR_APPS))
def test_an_app_needs_the_scope_itself(
    client: TestClient, org_b: UUID, use_key: UseKey, permission: Permission
) -> None:
    use_key(org_b, scopes=FOR_APPS - {permission})
    response = client.post(f"/needs/{permission.value}", headers=as_app())
    assert (response.status_code, code(response)) == (403, "forbidden")


def test_a_route_that_asks_for_a_person_never_gets_an_app(
    client: TestClient, org_b: UUID, use_key: UseKey
) -> None:
    use_key(org_b)
    response = client.get("/person", headers=as_app())
    assert (response.status_code, code(response)) == (403, "human_required")
    log_in(client, "clerk")
    assert client.get("/person").json() == "clerk"


# ---- What is recorded? ----


def test_an_apps_failed_request_is_saved_under_its_client(
    client: TestClient, org_b: UUID, use_key: UseKey, owner_engine: Engine
) -> None:
    use_key(org_b)
    assert client.get("/boom", headers=as_app()).status_code == 500
    with owner_engine.connect() as conn:
        row = conn.execute(text("SELECT route, org_id FROM error_events")).one()
    assert tuple(row) == ("/boom", org_b)


def test_a_key_is_never_logged_or_saved(
    client: TestClient,
    org_b: UUID,
    use_key: UseKey,
    owner_engine: Engine,
    capsys: pytest.CaptureFixture[str],
) -> None:
    use_key(org_b)
    unknown = "made-up-key-7f3a"
    refused = client.get("/boom", headers={"Authorization": f"Bearer {unknown}"})
    crashed = client.get("/boom", headers=as_app())
    assert (refused.status_code, crashed.status_code) == (401, 500)
    logged = capsys.readouterr()
    with owner_engine.connect() as conn:
        saved = str(conn.execute(text("SELECT * FROM error_events")).all())
    assert '"status": 401' in logged.out
    assert "RuntimeError" in logged.out
    assert "RuntimeError" in saved
    for key in (unknown, API_KEY):
        for place in (logged.out, logged.err, saved, refused.text, crashed.text):
            assert key not in place
