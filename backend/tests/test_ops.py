"""The health page: only for an Admin, and only this client's data."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from mizan.db import scope_to_org
from mizan.llm_calls import spent_today
from mizan.models import EmbeddingCall, ErrorEvent, IntegrationCall, Job, LlmCall, OauthCredential
from mizan.policy import Role
from tests.conftest import log_in

SUMMARY = "/api/v1/ops/summary"
NOW = datetime.now(UTC)


@pytest.fixture(autouse=True)
def now() -> None:
    """The start of each test. In a long run, this file is loaded minutes before."""
    global NOW
    NOW = datetime.now(UTC)


@pytest.fixture
def org(users: dict[Role, UUID], owner_engine: Engine) -> UUID:
    with owner_engine.connect() as conn:
        found: UUID = conn.scalars(text("SELECT id FROM orgs")).one()
        return found


@pytest.fixture
def other(org: UUID, owner_engine: Engine) -> UUID:
    with owner_engine.begin() as conn:
        made: UUID = conn.scalars(
            text("INSERT INTO orgs (name) VALUES ('Other') RETURNING id")
        ).one()
        return made


@pytest.fixture
def admin(app: FastAPI, users: dict[Role, UUID]) -> TestClient:
    client = TestClient(app)
    log_in(client, "admin")
    return client


def ago(**delta: float) -> datetime:
    return NOW - timedelta(**delta)


def llm(org: UUID, status: str = "ok", at: datetime | None = None, **more: Any) -> LlmCall:
    values = {
        "purpose": "extraction", "provider": "fake", "model": "m", "prompt_version": "1",
        "cost_usd": Decimal("0.01"), "is_worst_case": False, "price_version": "1",
        "latency_ms": 1000, **more,
    }  # fmt: skip
    return LlmCall(org_id=org, status=status, created_at=at or NOW, **values)


def embedding(org: UUID, status: str = "ok", at: datetime | None = None, **more: Any) -> Any:
    values = {
        "purpose": "question", "provider": "fake", "model": "m", "text_format": "1", "texts": 1,
        "cost_usd": Decimal("0.0001"), "is_worst_case": False, "price_version": "1",
        "latency_ms": 100, "input_tokens": 10, **more,
    }  # fmt: skip
    return EmbeddingCall(org_id=org, status=status, created_at=at or NOW, **values)


def google(org: UUID, status: str = "ok", at: datetime | None = None, **more: Any) -> Any:
    values = {"provider": "google", "operation": "sheets.append", "latency_ms": 200, **more}
    return IntegrationCall(org_id=org, status=status, created_at=at or NOW, **values)


def job(org: UUID, status: str, at: datetime | None = None, **more: Any) -> Job:
    values = {"type": "extract", "payload": {}, "idempotency_key": str(uuid4()), **more}
    at = at or NOW
    return Job(org_id=org, status=status, **{"run_after": at, "updated_at": at, **values})


def save(engine: Engine, *rows: Any) -> None:
    with Session(engine) as db, db.begin():
        db.add_all(rows)


def summary(client: TestClient) -> Any:
    found = client.get(SUMMARY)
    assert found.status_code == 200, found.text
    return found.json()


def service(client: TestClient, name: str) -> Any:
    [found] = [each for each in summary(client)["services"] if each["name"] == name]
    return found


def test_nothing_has_run_yet(admin: TestClient) -> None:
    shown = summary(admin)
    assert [(each["name"], each["state"]) for each in shown["services"]] == [
        ("ai", "no_calls"), ("policy_search", "no_calls"), ("google", "not_connected"),
        ("jobs", "no_calls"),
    ]  # fmt: skip
    assert shown["today"] == shown["week"] == shown["errors"] == []
    assert shown["budget"] == {"spent_usd": "0", "limit_usd": "2.00", "used_percent": 0}
    assert shown["jobs"] == {"waiting": 0, "running": 0, "failed_today": 0, "oldest_due_s": None}


def test_the_calls_by_purpose_for_today_and_the_week(
    admin: TestClient, org: UUID, owner_engine: Engine
) -> None:
    save(
        owner_engine,
        *(
            llm(org, latency_ms=n * 100, input_tokens=100, output_tokens=10, cached_tokens=None)
            for n in range(1, 20)
        ),
        llm(org, "timeout", latency_ms=60_000, cost_usd=Decimal("0.05"), is_worst_case=True),
        llm(org, purpose="investigation", input_tokens=5, output_tokens=5, cached_tokens=0),
        llm(org, "started", purpose="email_draft", latency_ms=None),  # still running
        embedding(org),
        embedding(org, purpose="document"),
        llm(org, at=ago(days=3), input_tokens=7),
        llm(org, at=ago(days=9)),
    )
    shown = summary(admin)
    by_purpose = {each["purpose"]: each for each in shown["today"]}
    assert by_purpose["extraction"] == {
        "purpose": "extraction", "calls": 20, "failed": 1, "median_ms": 1000, "p95_ms": 1900,
        "input_tokens": 1900, "output_tokens": 190, "cached_tokens": None, "cost_usd": "0.24",
    }  # fmt: skip
    assert by_purpose["investigation"]["cached_tokens"] == 0  # said, and none
    assert by_purpose["investigation"]["p95_ms"] is None  # too few calls
    assert (by_purpose["email_draft"]["calls"], by_purpose["email_draft"]["failed"]) == (1, 0)
    assert by_purpose["question"]["cost_usd"] == "0.0001"
    assert set(by_purpose) == {
        "extraction", "investigation", "email_draft", "question", "document",
    }  # fmt: skip
    week = {each["purpose"]: each for each in shown["week"]}
    assert (week["extraction"]["calls"], week["extraction"]["input_tokens"]) == (21, 1907)


def test_today_starts_at_midnight_in_india(
    admin: TestClient, org: UUID, owner_engine: Engine
) -> None:
    with owner_engine.connect() as conn:
        midnight = conn.scalars(text("SELECT date_trunc('day', now(), 'Asia/Kolkata')")).one()
    save(
        owner_engine,
        llm(org, at=midnight),
        llm(org, at=midnight - timedelta(seconds=1)),
        llm(org, at=midnight - timedelta(days=6)),
        llm(org, at=midnight - timedelta(days=6, seconds=1)),
    )
    shown = summary(admin)
    assert (shown["today"][0]["calls"], shown["week"][0]["calls"]) == (1, 3)


def test_the_budget_is_the_sum_that_stops_calls(
    app: FastAPI, admin: TestClient, org: UUID, owner_engine: Engine
) -> None:
    save(
        owner_engine,
        llm(org, cost_usd=Decimal("1.2")),
        embedding(org, cost_usd=Decimal("0.3")),
        llm(org, at=ago(days=2), cost_usd=Decimal("9")),
    )
    shown = summary(admin)["budget"]
    with Session(app.state.engine) as db:
        scope_to_org(db, org)
        assert Decimal(shown["spent_usd"]) == spent_today(db) == Decimal("1.5")
    assert (shown["limit_usd"], shown["used_percent"]) == ("2.00", 75)
    save(owner_engine, llm(org, cost_usd=Decimal("5")))
    assert summary(admin)["budget"]["used_percent"] == 100


def test_a_service_works_only_if_its_last_call_did(
    admin: TestClient, org: UUID, owner_engine: Engine
) -> None:
    save(owner_engine, llm(org, at=ago(hours=5)), llm(org, "rate_limited", at=ago(hours=6)))
    shown = service(admin, "ai")
    assert (shown["state"], shown["problem"], shown["since"]) == ("working", None, None)
    assert datetime.fromisoformat(shown["last_ok_at"]) == ago(hours=5)

    first = ago(hours=4)
    save(owner_engine, llm(org, "timeout", at=first), llm(org, "server_error", at=ago(hours=1)))
    shown = service(admin, "ai")
    assert (shown["state"], shown["problem"]) == ("failing", "server_error")
    assert datetime.fromisoformat(shown["since"]) == first  # of all failures since it last worked

    save(owner_engine, llm(org, "started", at=ago(seconds=5), latency_ms=None))
    assert service(admin, "ai")["state"] == "failing"  # a call that is running says nothing yet
    save(owner_engine, llm(org))
    assert service(admin, "ai")["state"] == "working"


def test_a_call_that_never_ended_counts_as_failed(
    admin: TestClient, org: UUID, owner_engine: Engine
) -> None:
    save(owner_engine, embedding(org, "started", at=ago(minutes=30), latency_ms=None))
    shown = service(admin, "policy_search")
    assert (shown["state"], shown["problem"]) == ("failing", "no_answer")
    assert summary(admin)["week"][0]["failed"] == 1
    assert summary(admin)["errors"][0]["what"] == "no_answer"


def credential(org: UUID, users: dict[Role, UUID], at: datetime) -> OauthCredential:
    return OauthCredential(
        org_id=org, status="connected", account_id="1", account_email="someone@x.example",
        refresh_token_encrypted=b"x", connected_by=users[Role.ADMIN], connected_at=at,
    )  # fmt: skip


def test_googles_test_permission_ends_seven_days_after_the_last_connection(
    app: FastAPI, admin: TestClient, org: UUID, users: dict[Role, UUID], owner_engine: Engine
) -> None:
    save(owner_engine, credential(org, users, ago(days=6)), google(org))
    assert service(admin, "google")["ends_at"] is None  # not in Google's test mode
    app.state.settings.google_test_mode = True
    shown = service(admin, "google")
    assert shown["state"] == "working"
    assert datetime.fromisoformat(shown["ends_at"]) == ago(days=6) + timedelta(days=7)

    with owner_engine.begin() as conn:
        conn.execute(text("UPDATE oauth_credentials SET connected_at = :at"), {"at": ago(days=8)})
    shown = service(admin, "google")
    assert (shown["state"], shown["problem"]) == ("failing", "expired")
    assert datetime.fromisoformat(shown["since"]) == ago(days=1)

    with owner_engine.begin() as conn:  # connected again
        conn.execute(text("UPDATE oauth_credentials SET connected_at = :at"), {"at": NOW})
    shown = service(admin, "google")
    assert datetime.fromisoformat(shown["ends_at"]) == NOW + timedelta(days=7)


def test_google_that_needs_a_new_connection_never_works(
    admin: TestClient, org: UUID, users: dict[Role, UUID], owner_engine: Engine
) -> None:
    broken = credential(org, users, ago(days=2))
    broken.status = "needs_reconnect"
    save(owner_engine, broken, google(org))
    shown = service(admin, "google")
    assert (shown["state"], shown["problem"]) == ("failing", "expired")


def test_the_jobs_of_this_client_only(
    admin: TestClient, org: UUID, other: UUID, owner_engine: Engine
) -> None:
    save(
        owner_engine,
        job(org, "queued", ago(seconds=90)),
        job(org, "queued", NOW + timedelta(hours=1)),  # not due yet
        job(org, "running", locked_until=NOW + timedelta(minutes=5)),
        job(org, "done", ago(minutes=1)),
        job(org, "failed", ago(days=3)),
        *(job(other, status, ago(hours=9)) for status in ("queued", "running", "failed")),
    )
    shown = summary(admin)
    oldest = shown["jobs"].pop("oldest_due_s")
    assert 90 <= oldest < 120
    assert shown["jobs"] == {"waiting": 2, "running": 1, "failed_today": 0}
    assert service(admin, "jobs")["state"] == "working"
    save(owner_engine, job(org, "failed", last_error="ValueError"))
    assert summary(admin)["jobs"]["failed_today"] == 1
    assert service(admin, "jobs")["problem"] == "job_failed"


def test_work_that_nobody_does_is_a_failure(
    admin: TestClient, org: UUID, owner_engine: Engine
) -> None:
    due = ago(minutes=20)
    save(owner_engine, job(org, "done", ago(hours=1)), job(org, "queued", due))
    shown = service(admin, "jobs")
    assert (shown["state"], shown["problem"]) == ("failing", "nothing_done")
    assert datetime.fromisoformat(shown["since"]) == due
    # A long queue that moves isn't one.
    save(owner_engine, job(org, "done", ago(minutes=1)))
    assert service(admin, "jobs")["state"] == "working"


def test_the_last_twenty_errors_without_anything_secret(
    admin: TestClient, org: UUID, other: UUID, owner_engine: Engine
) -> None:
    event = {
        "source": "worker", "category": "unhandled", "error_type": "SecretError",
        "location": "secret.py:1", "request_id": "req-event",
    }  # fmt: skip
    save(
        owner_engine,
        ErrorEvent(org_id=org, occurred_at=NOW, route="job:extract", **event),
        ErrorEvent(org_id=other, occurred_at=NOW, route="theirs", **event),
        ErrorEvent(org_id=None, occurred_at=NOW, route="nobody", **event),
        llm(org, "timeout", at=ago(minutes=1), request_id="req-llm"),
        embedding(org, "daily_limit", at=ago(minutes=2)),
        google(org, "no_access", at=ago(minutes=3), operation="gmail.send"),
        *(google(org, "server_error", at=ago(minutes=9 + n)) for n in range(30)),
        *(llm(other, "timeout") for _ in range(3)),
        llm(org),
    )
    errors = summary(admin)["errors"]
    assert len(errors) == 20
    assert [(e["where"], e["what"], e["place"], e["request_id"]) for e in errors[:5]] == [
        ("background", "unhandled", "job:extract", "req-event"),
        ("extraction", "timeout", None, "req-llm"),
        ("question", "daily_limit", None, None),
        ("google_email", "no_access", None, None),
        ("google_sheet", "server_error", None, None),
    ]
    assert "ecret" not in admin.get(SUMMARY).text


def test_unexpected_errors_are_counted_for_the_day_and_the_week(
    admin: TestClient, org: UUID, other: UUID, owner_engine: Engine
) -> None:
    def event(client: UUID | None, days: int = 0) -> ErrorEvent:
        return ErrorEvent(
            org_id=client, occurred_at=ago(days=days), source="api", category="unhandled",
            error_type="E",
        )  # fmt: skip

    save(
        owner_engine,
        *(event(org) for _ in range(25)),  # more than the list shows
        *(event(org, days) for days in (2, 6, 8)),
        event(other), event(None),
        google(org, "server_error"),  # a service's own failure isn't unexpected
    )  # fmt: skip
    assert summary(admin)["unexpected"] == {"today": 25, "week": 27}


def test_another_clients_calls_never_count(
    admin: TestClient, org: UUID, other: UUID, owner_engine: Engine
) -> None:
    before = summary(admin)
    save(owner_engine, llm(other), embedding(other, "timeout"), google(other), job(other, "failed"))
    after = summary(admin)
    assert before | {"checked_at": 0} == after | {"checked_at": 0}


def test_an_unknown_kind_of_failure_has_a_name_too(
    admin: TestClient, org: UUID, owner_engine: Engine
) -> None:
    save(owner_engine, llm(org, "something_new"))
    assert service(admin, "ai")["problem"] == "error"
