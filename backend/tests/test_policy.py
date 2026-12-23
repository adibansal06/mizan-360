"""Who may do what: docs/RECONCILIATION_POLICY.md section 6 and PRODUCT_REQUIREMENTS section 1."""

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from mizan.auth import require
from mizan.policy import Permission, Role, is_allowed
from tests.conftest import csrf, log_in

pytestmark = pytest.mark.usefixtures("users")

CLERK, MANAGER, ADMIN = Role.CLERK, Role.MANAGER, Role.ADMIN

EXPECTED = {
    Permission.WORK_CASES: {CLERK, MANAGER},
    Permission.CLEAR_MATCHED: {CLERK, MANAGER},
    Permission.CLEAR_DUPLICATE: {CLERK, MANAGER},
    Permission.SEND_EMAIL: {CLERK, MANAGER},
    Permission.DECIDE_HELD: {MANAGER},
    Permission.EDIT_POLICY: {MANAGER, ADMIN},
    Permission.MANAGE_USERS: {ADMIN},
    Permission.CONNECT_GOOGLE: {ADMIN},
}

# Every API route and who may call it. A new route fails the first test until it is listed here.
PUBLIC = {("post", "/api/v1/auth/login")}
HEALTH = {("get", "/healthz"), ("get", "/readyz")}
ROUTES = {
    ("get", "/api/v1/auth/me"): {CLERK, MANAGER, ADMIN},
    ("post", "/api/v1/auth/logout"): {CLERK, MANAGER, ADMIN},
    ("get", "/api/v1/users"): {ADMIN},
}


def test_permission_matrix_matches_the_policy_document() -> None:
    actual = {p: {r for r in Role if is_allowed(r, p)} for p in Permission}
    assert actual == EXPECTED


def test_every_route_is_listed_here(app: FastAPI) -> None:
    routes = {
        (method, path) for path, methods in app.openapi()["paths"].items() for method in methods
    }
    assert routes == PUBLIC | HEALTH | set(ROUTES)


@pytest.mark.parametrize("route", ROUTES)
def test_route_needs_login(client: TestClient, route: tuple[str, str]) -> None:
    assert client.request(route[0].upper(), route[1]).status_code == 401


@pytest.mark.parametrize("role", Role)
@pytest.mark.parametrize("route", ROUTES)
def test_route_allows_only_the_listed_roles(
    client: TestClient, route: tuple[str, str], role: Role
) -> None:
    log_in(client, role.value)
    status = client.request(route[0].upper(), route[1], headers=csrf(client)).status_code
    if role in ROUTES[route]:
        assert 200 <= status < 300
    else:
        assert status == 403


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
