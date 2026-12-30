"""Connecting Google (docs/SHEETS_SYNC.md §3.1). No test calls Google: see tests/google.py."""

import base64
import hashlib
from collections.abc import Iterator
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from mizan.config import GoogleSettings
from mizan.google import Google
from mizan.logging import configure_logging
from tests.conftest import csrf, log_in
from tests.google import ACCOUNT, CODE, REDIRECT, SECRETS, FakeGoogle, google_settings
from tests.test_documents import error_code
from tests.test_isolation import add_org, add_user

pytestmark = pytest.mark.usefixtures("users")

GOOGLE = "/api/v1/integrations/google"


@pytest.fixture
def fake(app: FastAPI) -> FakeGoogle:
    made = FakeGoogle()
    app.state.google = made.google
    return made


def browser(app: FastAPI, name: str) -> TestClient:
    opened = TestClient(app, follow_redirects=False)
    log_in(opened, name)
    return opened


@pytest.fixture
def admin(app: FastAPI) -> TestClient:
    return browser(app, "admin")


def start(client: TestClient) -> dict[str, str]:
    """Presses Connect. Gives what is in the address that the browser is sent to."""
    done = client.post(f"{GOOGLE}/connect", headers=csrf(client))
    assert done.status_code == 200, done.text
    assert done.headers["cache-control"] == "no-store"
    url = urlsplit(done.json()["url"])
    assert (url.scheme, url.netloc, url.path) == (
        "https", "accounts.google.com", "/o/oauth2/v2/auth",
    )  # fmt: skip
    return {name: value[0] for name, value in parse_qs(url.query).items()}


def come_back(client: TestClient, **query: str) -> dict[str, str]:
    """Google sends the browser back. Gives what the page is told."""
    done = client.get(f"{GOOGLE}/callback", params=query)
    assert done.status_code == 303, done.text
    to = urlsplit(done.headers["location"])
    assert (to.netloc, to.path) == ("", "/integrations")
    return {name: value[0] for name, value in parse_qs(to.query).items()}


def connect(client: TestClient) -> None:
    assert come_back(client, state=start(client)["state"], code=CODE) == {"google": "connected"}


def shown(client: TestClient) -> Any:
    found = client.get(GOOGLE)
    assert found.status_code == 200, found.text
    return found.json()


def everything_stored(engine: Engine) -> str:
    """Every row of every table, as text."""
    with engine.connect() as conn:
        tables = conn.scalars(
            text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
        ).all()
        rows = [
            conn.scalars(text(f"SELECT row_to_json(t)::text FROM {name} t")).all()  # noqa: S608
            for name in tables
        ]
    return "\n".join(row for found in rows for row in found)


# ---- Connect ----


def test_the_admin_connects_an_account(
    admin: TestClient, fake: FakeGoogle, owner_engine: Engine
) -> None:
    assert shown(admin)["state"] == "not_connected"
    asked = start(admin)
    assert asked["scope"].split() == [
        "openid", "email", "https://www.googleapis.com/auth/drive.file",
        "https://www.googleapis.com/auth/gmail.send",
    ]  # fmt: skip
    assert (asked["access_type"], asked["prompt"]) == ("offline", "consent")
    assert (asked["response_type"], asked["redirect_uri"]) == ("code", REDIRECT)
    assert come_back(admin, state=asked["state"], code=CODE) == {"google": "connected"}

    assert fake.verifier_seen and len(fake.verifier_seen) >= 43
    digest = hashlib.sha256(fake.verifier_seen.encode()).digest()
    assert asked["code_challenge_method"] == "S256"
    assert asked["code_challenge"] == base64.urlsafe_b64encode(digest).decode().rstrip("=")

    found = shown(admin)
    assert (found["state"], found["account"], found["connected_by"]) == (
        "connected", ACCOUNT, "Admin",
    )  # fmt: skip
    assert found["connected_at"] and not found["ends_soon"]
    with owner_engine.connect() as conn:
        event = conn.execute(
            text(
                "SELECT row_to_json(e)::text FROM audit_events e WHERE action = 'google.connected'"
            )
        ).scalar_one()
    assert ACCOUNT not in event


def test_the_tokens_are_only_stored_encrypted(
    admin: TestClient, fake: FakeGoogle, owner_engine: Engine
) -> None:
    asked = start(admin)
    stored = everything_stored(owner_engine)
    assert asked["state"] not in stored
    come_back(admin, state=asked["state"], code=CODE)
    stored = everything_stored(owner_engine)
    assert fake.verifier_seen and fake.verifier_seen not in stored
    assert ACCOUNT in stored  # so this looks in the right place
    for secret in SECRETS:
        assert secret not in stored


def test_no_secret_in_a_log_or_an_answer(
    admin: TestClient, fake: FakeGoogle, capsys: pytest.CaptureFixture[str]
) -> None:
    configure_logging("DEBUG")
    said = []
    for _ in range(2):
        state = start(admin)["state"]
        said.append(admin.get(f"{GOOGLE}/callback", params={"state": state, "code": CODE}))
    said.append(admin.get(GOOGLE))
    for failure in (400, 403, 500, httpx2.ReadTimeout("slow")):
        state = start(admin)["state"]
        fake.failures = [failure]
        said.append(admin.get(f"{GOOGLE}/callback", params={"state": state, "code": CODE}))
        fake.failures = [failure]
        said.append(admin.post(f"{GOOGLE}/disconnect", headers=csrf(admin)))
    everywhere = capsys.readouterr().out + "".join(f"{r.text}{r.headers}" for r in said)
    assert "external_call" in everywhere
    for secret in SECRETS:
        assert secret not in everywhere


@pytest.mark.parametrize(
    ("unticked", "missing"),
    [("drive.file", "drive.file"), ("gmail.send", "gmail.send"), ("userinfo.email", "email")],
)
def test_an_unticked_permission_is_named(
    admin: TestClient, fake: FakeGoogle, unticked: str, missing: str
) -> None:
    fake.scopes = " ".join(s for s in fake.scopes.split() if not s.endswith(unticked))
    told = come_back(admin, state=start(admin)["state"], code=CODE)
    assert told == {"google": "missing_permission", "missing": missing}
    assert shown(admin)["state"] == "not_connected"
    assert fake.is_withdrawn  # nothing is left behind at Google


def test_an_unticked_permission_leaves_the_present_connection_alone(
    admin: TestClient, fake: FakeGoogle
) -> None:
    connect(admin)
    fake.scopes = "openid https://www.googleapis.com/auth/userinfo.email"
    told = come_back(admin, state=start(admin)["state"], code=CODE)
    assert told == {"google": "missing_permission", "missing": "drive.file,gmail.send"}
    assert shown(admin)["state"] == "connected"
    assert not fake.is_withdrawn


def test_the_person_says_no(admin: TestClient, fake: FakeGoogle) -> None:
    told = come_back(admin, state=start(admin)["state"], error="access_denied")
    assert told == {"google": "refused"}
    assert fake.calls == []


@pytest.mark.parametrize(
    ("failure", "says"),
    [(500, "unavailable"), (429, "unavailable"), (httpx2.ReadTimeout("slow"), "unavailable"),
     ((401, {"error": "invalid_client"}), "bad_client"),
     ((400, {"error": "invalid_grant"}), "failed")],
)  # fmt: skip
def test_google_fails_while_connecting(
    admin: TestClient, fake: FakeGoogle, failure: Any, says: str
) -> None:
    state = start(admin)["state"]
    fake.failures = [failure]
    assert come_back(admin, state=state, code=CODE) == {"google": says}
    assert shown(admin)["state"] == "not_connected"


# ---- `state` ----


def test_a_wrong_or_missing_state_is_refused(admin: TestClient, fake: FakeGoogle) -> None:
    start(admin)
    for query in ({"state": "x" * 43}, {"state": ""}, {}):
        assert come_back(admin, code=CODE, **query) == {"google": "link_not_valid"}
    assert fake.calls == []


def test_a_state_works_once(admin: TestClient, fake: FakeGoogle) -> None:
    state = start(admin)["state"]
    come_back(admin, state=state, code=CODE)
    assert come_back(admin, state=state, code=CODE) == {"google": "link_not_valid"}
    assert fake.count("token.exchange") == 1


def test_a_state_ends_after_ten_minutes(
    admin: TestClient, fake: FakeGoogle, owner_engine: Engine
) -> None:
    state = start(admin)["state"]
    with owner_engine.begin() as conn:
        left = conn.scalar(text("SELECT expires_at - now() <= interval '10 min' FROM oauth_states"))
        assert left
        conn.execute(text("UPDATE oauth_states SET expires_at = now()"))
    assert come_back(admin, state=state, code=CODE) == {"google": "link_not_valid"}
    assert fake.calls == []


def test_a_state_belongs_to_the_session_that_started_it(
    app: FastAPI, admin: TestClient, fake: FakeGoogle, owner_engine: Engine
) -> None:
    """Otherwise someone could make an admin connect the attacker's Google account."""
    add_user(owner_engine, add_org(owner_engine, "Riverbend"), "stranger")
    state = start(admin)["state"]
    for name in ("admin", "stranger"):  # the same person in another browser, and another client
        other = browser(app, name)
        assert come_back(other, state=state, code=CODE) == {"google": "link_not_valid"}
    assert fake.calls == []
    assert come_back(admin, state=state, code=CODE) == {"google": "connected"}  # still good


@pytest.mark.parametrize("name", ["clerk", "manager"])
def test_only_an_admin_connects(
    app: FastAPI, admin: TestClient, fake: FakeGoogle, name: str
) -> None:
    client = browser(app, name)
    state = start(admin)["state"]
    for done in (
        client.get(GOOGLE),
        client.post(f"{GOOGLE}/connect", headers=csrf(client)),
        client.post(f"{GOOGLE}/disconnect", headers=csrf(client)),
        client.get(f"{GOOGLE}/callback", params={"state": state, "code": CODE}),
    ):
        assert (done.status_code, error_code(done)) == (403, "forbidden")
    assert fake.calls == []


# ---- Seven days, and disconnecting ----


@pytest.mark.parametrize(("days", "soon"), [(4, False), (5, True), (8, True)])
def test_a_warning_from_day_five(
    app: FastAPI,
    admin: TestClient,
    fake: FakeGoogle,
    owner_engine: Engine,
    days: int,
    soon: bool,
) -> None:
    app.state.settings.google_test_mode = True
    connect(admin)
    with owner_engine.begin() as conn:
        conn.execute(
            text("UPDATE oauth_credentials SET connected_at = now() - make_interval(days => :d)"),
            {"d": days},
        )
    assert shown(admin)["ends_soon"] is soon
    app.state.settings.google_test_mode = False  # then it doesn't end by itself
    assert (shown(admin)["ends_soon"], shown(admin)["ends_at"]) == (False, None)
    app.state.settings.google_test_mode = True
    connect(admin)
    assert shown(admin)["ends_soon"] is False


def test_disconnect_withdraws_the_permission_and_forgets_the_token(
    admin: TestClient, fake: FakeGoogle, owner_engine: Engine
) -> None:
    connect(admin)
    done = admin.post(f"{GOOGLE}/disconnect", headers=csrf(admin))
    assert (done.status_code, done.json()) == (200, {"withdrawn_at_google": True})
    assert fake.is_withdrawn
    assert (shown(admin)["state"], shown(admin)["account"]) == ("not_connected", None)
    with owner_engine.connect() as conn:
        assert conn.scalar(text("SELECT refresh_token_encrypted FROM oauth_credentials")) is None
    again = admin.post(f"{GOOGLE}/disconnect", headers=csrf(admin))
    assert (again.status_code, error_code(again)) == (409, "not_connected")


def test_disconnect_when_it_was_already_withdrawn_at_google(
    admin: TestClient, fake: FakeGoogle
) -> None:
    connect(admin)
    fake.is_withdrawn = True
    assert admin.post(f"{GOOGLE}/disconnect", headers=csrf(admin)).status_code == 200


def test_disconnect_while_google_is_down_changes_nothing(
    admin: TestClient, fake: FakeGoogle
) -> None:
    connect(admin)
    fake.failures = [503]
    done = admin.post(f"{GOOGLE}/disconnect", headers=csrf(admin))
    assert (done.status_code, error_code(done)) == (503, "google_unavailable")
    assert shown(admin)["state"] == "connected"


def test_another_account_replaces_the_first(admin: TestClient, fake: FakeGoogle) -> None:
    connect(admin)
    fake.account = "someone.else@example.com"
    connect(admin)
    assert shown(admin)["account"] == "someone.else@example.com"
    assert fake.count("token.revoke") == 1  # the first one's


# ---- Settings ----


def test_without_settings_the_page_says_so(app: FastAPI, admin: TestClient) -> None:
    found = shown(admin)  # the `app` fixture has none
    assert (found["set_up"], found["state"]) == (False, "not_connected")
    assert "TOKEN_ENCRYPTION_KEY" in found["missing_settings"]
    done = admin.post(f"{GOOGLE}/connect", headers=csrf(admin))
    assert (done.status_code, error_code(done)) == (409, "google_not_set_up")


@pytest.mark.parametrize(
    ("changes", "named"),
    [
        ({}, []),
        ({"google_picker_api_key": None}, ["GOOGLE_PICKER_API_KEY"]),
        ({"token_encryption_key": "generate-with-cryptography-fernet"}, ["TOKEN_ENCRYPTION_KEY"]),
        ({"google_project_number": "my-project"}, ["GOOGLE_PROJECT_NUMBER"]),
        ({"google_oauth_redirect_uri": "http://mizan.example.com/api/v1/integrations/google/callback"},
         ["GOOGLE_OAUTH_REDIRECT_URI"]),
        ({"google_oauth_redirect_uri": "https://mizan.example.com/"},
         ["GOOGLE_OAUTH_REDIRECT_URI"]),
    ],
)  # fmt: skip
def test_a_missing_or_wrong_setting_is_named(changes: dict[str, Any], named: list[str]) -> None:
    settings = google_settings(**changes)
    assert settings.missing == named
    for value in ("generate-with", "my-project", CODE):
        assert value not in " ".join(settings.missing)


def test_the_secrets_are_hidden_when_settings_are_printed() -> None:
    printed = repr(google_settings())
    for secret in SECRETS:
        assert secret not in printed


@pytest.fixture
def other_key() -> Iterator[Google]:
    yield Google(google_settings(token_encryption_key=Fernet.generate_key().decode()))


def test_a_changed_encryption_key_asks_to_connect_again(
    app: FastAPI, admin: TestClient, fake: FakeGoogle, other_key: Google
) -> None:
    connect(admin)
    app.state.google = other_key
    done = admin.post(f"{GOOGLE}/disconnect", headers=csrf(admin))
    assert done.json() == {"withdrawn_at_google": False}


def test_empty_values_mean_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in GoogleSettings.model_fields:
        monkeypatch.setenv(name.upper(), "")
    assert len(GoogleSettings(_env_file=None).missing) == 6
