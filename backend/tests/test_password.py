"""Changing your own password."""

import json
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.exc import ProgrammingError

from mizan.config import Settings
from mizan.main import create_app
from tests.conftest import PASSWORD, csrf, log_in
from tests.test_auth import LOGIN, ME, audit_actions, run_sql, try_login

pytestmark = pytest.mark.usefixtures("users")

CHANGE = "/api/v1/auth/password"
NEW = "  a Brand new sentence, ₹12  "


def change(client: TestClient, now: str = PASSWORD, new: str = NEW, **headers: str) -> Any:
    body = {"current_password": now, "new_password": new}
    return client.post(CHANGE, json=body, headers=headers or csrf(client))


def code_of(response: Any) -> str:
    code: str = response.json()["error"]["code"]
    return code


def test_the_new_password_counts_exactly_as_typed(app: FastAPI, client: TestClient) -> None:
    log_in(client, "clerk")
    assert client.get(ME).json()["can_change_password"] is True
    assert change(client).status_code == 200
    other = TestClient(app)
    assert try_login(other, "clerk", PASSWORD).status_code == 401
    assert try_login(other, "clerk", NEW.strip()).status_code == 401  # nothing is trimmed
    log_in(other, "clerk", NEW)


def test_only_this_session_goes_on_and_it_is_a_new_one(app: FastAPI, client: TestClient) -> None:
    phone, colleague = TestClient(app), TestClient(app)
    log_in(client, "clerk")
    log_in(phone, "clerk")
    log_in(colleague, "manager")
    old = dict(client.cookies)
    assert change(client).status_code == 200
    assert client.get(ME).status_code == 200
    assert client.cookies["mizan_session"] != old["mizan_session"]
    assert client.cookies["mizan_csrf"] != old["mizan_csrf"]
    assert client.post("/api/v1/auth/logout", headers=csrf(client)).status_code == 204
    assert phone.get(ME).status_code == 401
    assert colleague.get(ME).status_code == 200
    thief = TestClient(app, cookies=old)
    assert thief.get(ME).status_code == 401


def test_the_csrf_check_counts(client: TestClient) -> None:
    log_in(client, "clerk")
    assert code_of(change(client, **{"X-CSRF-Token": "wrong"})) == "csrf_failed"


@pytest.mark.parametrize(
    ("new", "code", "problem"),
    [
        ("elevenchars", "validation_error", "string_too_short"),
        ("x" * 201, "validation_error", "string_too_long"),
        ("\ud800 is half a letter", "validation_error", "string_unicode"),
        (PASSWORD, "invalid_password", "same_as_now"),
    ],
)
def test_what_a_new_password_may_not_be(
    client: TestClient, new: str, code: str, problem: str
) -> None:
    log_in(client, "clerk")
    body = json.dumps({"current_password": PASSWORD, "new_password": new})
    headers = {**csrf(client), "Content-Type": "application/json"}
    answer = client.post(CHANGE, content=body, headers=headers)
    assert (answer.status_code, code_of(answer)) == (422, code)
    assert answer.json()["error"]["details"][0]["problem"] == problem
    assert len(new) < 5 or new[:12] not in answer.text


def test_it_may_not_be_the_username(client: TestClient, owner_engine: Engine) -> None:
    run_sql(owner_engine, "UPDATE users SET username = 'a.long.username' WHERE role = 'clerk'")
    log_in(client, "a.long.username")
    answer = change(client, new="A.Long.Username")
    assert (answer.status_code, code_of(answer)) == (422, "invalid_password")
    assert answer.json()["error"]["details"][0]["problem"] == "is_the_username"


def test_wrong_ones_count_towards_the_login_limits(app: FastAPI, client: TestClient) -> None:
    log_in(client, "clerk")
    for _ in range(4):
        wrong = change(client, now="a guess")
        assert (wrong.status_code, code_of(wrong)) == (403, "wrong_password")
    assert try_login(client, "clerk").status_code == 401  # the fifth, at the login page
    blocked = change(client)  # right, but too late
    assert (blocked.status_code, code_of(blocked)) == (429, "too_many_attempts")
    assert int(blocked.headers["Retry-After"]) == 15 * 60
    assert client.get(ME).status_code == 200  # still logged in
    assert try_login(TestClient(app), "clerk", PASSWORD).status_code == 429


def test_nothing_secret_is_kept_or_said(
    app: FastAPI, client: TestClient, owner_engine: Engine, capsys: pytest.CaptureFixture[str]
) -> None:
    log_in(client, "clerk")
    answers = [change(client, now="my old guess"), change(client, new="tooshort"), change(client)]
    assert [each.status_code for each in answers] == [403, 422, 200]
    with owner_engine.connect() as conn:
        rows = conn.execute(
            text("SELECT action, before, after FROM audit_events ORDER BY created_at")
        )
        kept = [tuple(row) for row in rows]
        hashes = list(conn.scalars(text("SELECT password_hash FROM users")))
    assert kept == [
        ("auth.login", None, None),
        ("auth.password_change_failed", None, None),
        ("auth.password_changed", None, None),
    ]
    said = capsys.readouterr().out + "".join(each.text for each in answers)
    for secret in (PASSWORD, NEW, "my old guess", "tooshort", *hashes, "argon2"):
        assert secret not in said


def test_the_public_demo_refuses_it(
    make_settings: Callable[..., Settings], app_url: str, owner_engine: Engine
) -> None:
    demo = create_app(make_settings(database_url=app_url, allow_password_change=False))
    client = TestClient(demo)
    log_in(client, "clerk")
    assert client.get(ME).json()["can_change_password"] is False
    refused = change(client)
    assert (refused.status_code, code_of(refused)) == (403, "shared_account")
    assert refused.json()["error"]["message"] == (
        "These demo accounts are shared, so their password can't be changed here."
    )
    assert audit_actions(owner_engine) == ["auth.login"]
    log_in(client, "clerk")
    demo.state.engine.dispose()


def test_the_app_can_change_nothing_else_about_a_user(app: FastAPI) -> None:
    with (
        app.state.engine.connect() as conn,
        pytest.raises(ProgrammingError, match="permission denied"),
    ):
        conn.execute(text("UPDATE users SET role = 'admin'"))


def test_two_changes_at_once_end_with_one_password(app: FastAPI) -> None:
    browsers = [TestClient(app) for _ in range(4)]
    for each in browsers:
        log_in(each, "clerk")
    news = [f"the password of browser {n}" for n in range(4)]
    with ThreadPoolExecutor() as pool:
        answers = list(pool.map(lambda n: change(browsers[n], new=news[n]), range(4)))
    codes = [each.status_code for each in answers]
    assert codes.count(200) == 1 and set(codes) <= {200, 401, 403}
    fresh = TestClient(app)
    response = fresh.post(LOGIN, json={"username": "clerk", "password": news[codes.index(200)]})
    assert response.status_code == 200
