"""Who may do what: docs/RECONCILIATION_POLICY.md section 6 and PRODUCT_REQUIREMENTS section 1."""

from collections.abc import Callable
from dataclasses import dataclass
from uuid import UUID

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from mizan.auth import ClientApp, require
from mizan.policy import CLIENT_APP_PERMISSIONS, Permission, Role, is_allowed
from tests.conftest import as_app, csrf, log_in

pytestmark = pytest.mark.usefixtures("users")

CLERK, MANAGER, ADMIN = Role.CLERK, Role.MANAGER, Role.ADMIN

EXPECTED = {
    Permission.UPLOAD_DOCUMENTS: {CLERK, MANAGER},
    Permission.READ_RECORDS: {CLERK, MANAGER, ADMIN},
    Permission.RUN_INVESTIGATION: {CLERK, MANAGER},
    Permission.WORK_CASES: {CLERK, MANAGER},
    Permission.CLEAR_MATCHED: {CLERK, MANAGER},
    Permission.CLEAR_DUPLICATE: {CLERK, MANAGER},
    Permission.SEND_EMAIL: {CLERK, MANAGER},
    Permission.DECIDE_HELD: {MANAGER},
    Permission.EDIT_POLICY: {MANAGER, ADMIN},
    Permission.MANAGE_USERS: {ADMIN},
    Permission.CONNECT_GOOGLE: {ADMIN},
}


@dataclass(frozen=True)
class Access:
    roles: frozenset[Role]
    apps: bool  # may a client app with the right scope call it?


CALLERS = ["nobody", *(role.value for role in Role), "app with all scopes", "app with no scopes"]

# Every API route and who may call it. A new route fails the first test until it is listed here.
PUBLIC = {("post", "/api/v1/auth/login")}
HEALTH = {("get", "/healthz"), ("get", "/readyz")}
ROUTES = {
    ("get", "/api/v1/auth/me"): Access(frozenset(Role), apps=False),
    ("post", "/api/v1/auth/logout"): Access(frozenset(Role), apps=False),
    ("get", "/api/v1/users"): Access(frozenset({ADMIN}), apps=False),
}


def test_permission_matrix_matches_the_policy_document() -> None:
    actual = {p: {r for r in Role if is_allowed(r, p)} for p in Permission}
    assert actual == EXPECTED


def test_every_route_is_listed_here(app: FastAPI) -> None:
    routes = {
        (method, path) for path, methods in app.openapi()["paths"].items() for method in methods
    }
    assert routes == PUBLIC | HEALTH | set(ROUTES)


@pytest.mark.parametrize("caller", CALLERS)
@pytest.mark.parametrize("route", ROUTES)
def test_every_route_with_every_caller(
    client: TestClient,
    users: dict[Role, UUID],
    owner_engine: Engine,
    use_key: Callable[..., ClientApp],
    route: tuple[str, str],
    caller: str,
) -> None:
    access = ROUTES[route]
    headers = {}
    expected = None  # the refusal's status and code, or None if the caller is let in
    if caller == "nobody":
        expected = (401, "not_logged_in")
    elif caller in set(Role):
        log_in(client, caller)
        headers = csrf(client)
        if caller not in access.roles:
            expected = (403, "forbidden")
    else:
        with owner_engine.connect() as conn:
            org_id = conn.scalars(text("SELECT id FROM orgs")).one()
        has_scopes = caller == "app with all scopes"
        use_key(org_id, scopes=CLIENT_APP_PERMISSIONS if has_scopes else ())
        headers = as_app()
        if not access.apps:
            expected = (403, "human_required")
        elif not has_scopes:
            expected = (403, "forbidden")

    response = client.request(route[0].upper(), route[1], headers=headers)
    if expected:
        assert (response.status_code, response.json()["error"]["code"]) == expected
    else:
        assert 200 <= response.status_code < 300


@pytest.mark.parametrize(
    "header", ["Bearer made-up-key", "Bearer", "Basic YWRtaW46eA==", "letmein", ""]
)
@pytest.mark.parametrize("route", ROUTES)
def test_an_authorization_header_never_falls_back_to_the_cookie(
    client: TestClient, route: tuple[str, str], header: str
) -> None:
    log_in(client, "admin")
    response = client.request(
        route[0].upper(), route[1], headers={**csrf(client), "Authorization": header}
    )
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "invalid_api_key"
    assert client.get("/api/v1/auth/me").status_code == 200  # the login itself is untouched


def test_clerk_on_a_manager_action_is_403(app: FastAPI) -> None:
    @app.post("/decide", dependencies=[Depends(require(Permission.DECIDE_HELD))])
    def decide() -> dict[str, bool]:
        return {"decided": True}

    for role, expected in ((CLERK, 403), (MANAGER, 200), (ADMIN, 403)):
        with TestClient(app) as client:
            log_in(client, role.value)
            response = client.post("/decide", headers=csrf(client))
            assert response.status_code == expected
            if expected == 403:
                assert response.json()["error"]["code"] == "forbidden"


def test_users_list_shows_no_password_data(client: TestClient) -> None:
    log_in(client, "admin")
    response = client.get("/api/v1/users")
    assert [u["username"] for u in response.json()] == ["admin", "clerk", "manager"]
    assert "argon2" not in response.text
    assert set(response.json()[0]) == {"id", "username", "display_name", "role", "is_active"}
