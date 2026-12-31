from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx2 import Response
from sqlalchemy import Engine, text

from mizan.config import Settings
from mizan.main import create_app
from mizan.policy import Role
from tests.conftest import PASSWORD, csrf, log_in

pytestmark = pytest.mark.usefixtures("users")

LOGIN, LOGOUT, ME = "/api/v1/auth/login", "/api/v1/auth/logout", "/api/v1/auth/me"


def try_login(client: TestClient, username: str, password: str = "wrong") -> Response:
    response: Response = client.post(LOGIN, json={"username": username, "password": password})
    return response


def run_sql(engine: Engine, statement: str) -> None:
    with engine.begin() as conn:
        conn.execute(text(statement))


def audit_actions(engine: Engine) -> list[str]:
    with engine.connect() as conn:
        return list(conn.scalars(text("SELECT action FROM audit_events ORDER BY created_at")))


# ---- Login, me, logout ----


def test_login_then_me(client: TestClient, users: dict[Role, UUID]) -> None:
    response = try_login(client, "clerk", PASSWORD)
    expected = {
        "id": str(users[Role.CLERK]),
        "username": "clerk",
        "display_name": "Clerk",
        "role": "clerk",
        "can_change_password": True,
    }
    assert response.status_code == 200
    assert response.json() == expected
    assert client.get(ME).json() == expected


def test_username_ignores_case_and_surrounding_spaces(client: TestClient) -> None:
    log_in(client, "  Clerk ")


def test_wrong_password_and_unknown_user_look_the_same(client: TestClient) -> None:
    wrong, unknown = try_login(client, "clerk"), try_login(client, "nobody")
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json()["error"]["code"] == "invalid_credentials"
    for body in (wrong.json()["error"], unknown.json()["error"]):
        body.pop("request_id")
    assert wrong.json()["error"]["message"] == unknown.json()["error"]["message"]
    assert "set-cookie" not in wrong.headers


def test_inactive_user_cannot_log_in_and_loses_open_sessions(
    client: TestClient, owner_engine: Engine
) -> None:
    log_in(client, "clerk")
    run_sql(owner_engine, "UPDATE users SET is_active = false WHERE username = 'clerk'")
    assert client.get(ME).status_code == 401
    assert try_login(client, "clerk", PASSWORD).status_code == 401


def test_me_without_login_is_401(client: TestClient) -> None:
    response = client.get(ME)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "not_logged_in"


def test_made_up_session_cookie_is_401(client: TestClient) -> None:
    client.cookies.set("mizan_session", "made-up")
    assert client.get(ME).status_code == 401


def test_logout_ends_the_session_on_the_server(client: TestClient) -> None:
    log_in(client, "clerk")
    stolen = client.cookies["mizan_session"]
    assert client.post(LOGOUT, headers=csrf(client)).status_code == 204
    assert "mizan_session" not in client.cookies
    client.cookies.set("mizan_session", stolen)
    assert client.get(ME).status_code == 401


def test_session_expires(client: TestClient, owner_engine: Engine) -> None:
    log_in(client, "clerk")
    with owner_engine.connect() as conn:
        hours = conn.scalar(
            text("SELECT extract(epoch FROM expires_at - created_at) / 3600 FROM sessions")
        )
    assert hours == pytest.approx(12)
    run_sql(owner_engine, "UPDATE sessions SET expires_at = now() - interval '1 second'")
    assert client.get(ME).status_code == 401


def test_logging_in_again_replaces_the_old_session(client: TestClient) -> None:
    log_in(client, "clerk")
    old = client.cookies["mizan_session"]
    log_in(client, "clerk")
    new = client.cookies["mizan_session"]
    assert new != old
    client.cookies.clear()
    client.cookies.set("mizan_session", old)
    assert client.get(ME).status_code == 401


# ---- What is stored and sent ----


def test_session_cookie_flags(
    make_settings: Callable[..., Settings], app_url: str, client: TestClient
) -> None:
    demo = create_app(make_settings(app_env="demo", database_url=app_url))
    with TestClient(demo, base_url="https://testserver") as public:
        cookies = try_login(public, "clerk", PASSWORD).headers.get_list("set-cookie")
    session = next(c for c in cookies if c.startswith("mizan_session="))
    csrf_cookie = next(c for c in cookies if c.startswith("mizan_csrf="))
    for flag in ("HttpOnly", "Secure", "SameSite=lax", "Path=/"):
        assert flag in session
    assert "Secure" in csrf_cookie
    assert "HttpOnly" not in csrf_cookie  # the frontend has to read this one

    local = try_login(client, "clerk", PASSWORD).headers.get_list("set-cookie")
    assert not any("Secure" in c for c in local)  # local development is plain http


def test_database_holds_no_usable_credentials(client: TestClient, owner_engine: Engine) -> None:
    log_in(client, "clerk")
    try_login(client, "typed-my-password-here")
    with owner_engine.connect() as conn:
        dump = "\n".join(
            str(row)
            for table in ("users", "sessions", "login_attempts", "audit_events")
            for row in conn.execute(text(f"SELECT * FROM {table}"))  # noqa: S608
        )
    assert "$argon2id$" in dump
    for secret in (PASSWORD, client.cookies["mizan_session"], "typed-my-password-here"):
        assert secret not in dump


# ---- CSRF ----


@pytest.mark.parametrize("headers", [{}, {"X-CSRF-Token": "wrong"}, {"X-CSRF-Token": "é"}])
def test_change_without_a_valid_csrf_token_is_403(
    client: TestClient, headers: dict[str, str]
) -> None:
    log_in(client, "clerk")
    encoded = [(k.encode(), v.encode()) for k, v in headers.items()]
    response = client.post(LOGOUT, headers=encoded)
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "csrf_failed"
    assert client.get(ME).status_code == 200  # still logged in


def test_csrf_token_from_another_session_is_403(app: FastAPI, client: TestClient) -> None:
    other = TestClient(app)
    log_in(other, "clerk")
    log_in(client, "clerk")
    assert client.post(LOGOUT, headers=csrf(other)).status_code == 403


def test_login_from_another_website_is_403(client: TestClient) -> None:
    response = client.post(
        LOGIN,
        json={"username": "clerk", "password": PASSWORD},
        headers={"Sec-Fetch-Site": "cross-site"},
    )
    assert response.status_code == 403


# ---- Rate limit: per username + address, per address, per username ----


@pytest.fixture
def from_address(app: FastAPI, client: TestClient) -> Callable[[int], TestClient]:
    """A separate browser at its own network address."""
    return lambda n: TestClient(app, client=(f"10.0.0.{n}", 50000))


def test_sixth_wrong_password_is_blocked_even_if_then_correct(client: TestClient) -> None:
    assert [try_login(client, "clerk").status_code for _ in range(5)] == [401] * 5
    blocked = try_login(client, "clerk", PASSWORD)
    assert blocked.status_code == 429
    assert blocked.json()["error"]["code"] == "too_many_attempts"
    assert int(blocked.headers["Retry-After"]) > 0
    log_in(client, "manager")  # other users at this address are unaffected


def test_owner_elsewhere_is_not_locked_out_by_an_attacker(
    from_address: Callable[[int], TestClient],
) -> None:
    attacker, owner = from_address(1), from_address(2)
    assert [try_login(attacker, "clerk").status_code for _ in range(5)] == [401] * 5
    assert try_login(attacker, "clerk").status_code == 429
    log_in(owner, "clerk")
    # The owner's success must not hand the attacker five fresh guesses.
    assert try_login(attacker, "clerk").status_code == 429


def test_block_ends_after_15_minutes(client: TestClient, owner_engine: Engine) -> None:
    for _ in range(5):
        try_login(client, "clerk")
    run_sql(owner_engine, "UPDATE login_attempts SET attempted_at = now() - interval '14 minutes'")
    assert try_login(client, "clerk", PASSWORD).status_code == 429
    run_sql(owner_engine, "UPDATE login_attempts SET attempted_at = now() - interval '16 minutes'")
    log_in(client, "clerk")


def test_successful_login_resets_the_count_at_that_address(client: TestClient) -> None:
    for _ in range(2):
        for _ in range(4):
            assert try_login(client, "clerk").status_code == 401
        log_in(client, "clerk")


def test_one_address_is_blocked_after_20_failures(
    from_address: Callable[[int], TestClient],
) -> None:
    attacker = from_address(1)
    assert {try_login(attacker, f"user{n}").status_code for n in range(20)} == {401}
    assert try_login(attacker, "clerk", PASSWORD).status_code == 429
    log_in(from_address(2), "clerk")


def test_one_username_is_blocked_everywhere_after_50_failures(
    from_address: Callable[[int], TestClient],
) -> None:
    for n in range(10):
        attacker = from_address(n)
        assert {try_login(attacker, "clerk").status_code for _ in range(5)} == {401}
    assert try_login(from_address(99), "clerk", PASSWORD).status_code == 429
    log_in(from_address(99), "manager")


def test_parallel_guesses_cannot_beat_the_limit(client: TestClient) -> None:
    with ThreadPoolExecutor(10) as pool:
        results = pool.map(lambda _: try_login(client, "clerk").status_code, range(10))
    assert Counter(results) == {401: 5, 429: 5}


def test_parallel_guesses_at_many_usernames_cannot_beat_the_address_limit(
    client: TestClient,
) -> None:
    with ThreadPoolExecutor(10) as pool:
        results = pool.map(lambda n: try_login(client, f"user{n}").status_code, range(30))
    assert Counter(results) == {401: 20, 429: 10}


# ---- Audit ----


def test_login_events_are_audited(client: TestClient, owner_engine: Engine) -> None:
    for _ in range(5):
        try_login(client, "clerk")
    try_login(client, "clerk")
    log_in(client, "manager")
    client.post(LOGOUT, headers=csrf(client))
    assert audit_actions(owner_engine) == [
        *["auth.login_failed"] * 5,
        "auth.login_blocked",
        "auth.login",
        "auth.logout",
    ]


def test_audit_row_says_who_what_and_which_request(
    client: TestClient, owner_engine: Engine, users: dict[Role, UUID]
) -> None:
    response = try_login(client, "manager", PASSWORD)
    with owner_engine.connect() as conn:
        row = conn.execute(text("SELECT * FROM audit_events")).one()
    assert row.actor_user_id == row.entity_id == users[Role.MANAGER]
    assert (row.action, row.entity_type) == ("auth.login", "user")
    assert row.request_id == response.headers["X-Request-ID"]
    assert row.org_id is not None
