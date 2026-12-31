"""Confirming and sending an email. Gmail is the pretend one of tests/google.py: nothing here can
send a real email."""

# ruff: noqa: F811 - the fixtures of other files

import base64
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from email import message_from_bytes, policy
from typing import Any
from uuid import UUID, uuid4

import httpx2
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from mizan import worker
from mizan.config import EmailSettings
from mizan.emails import sending, write
from mizan.google import GMAIL_SEND
from mizan.logging import configure_logging
from mizan.policy import Role
from tests.ai import make_ai
from tests.conftest import as_app, csrf, log_in
from tests.emails import ADDRESS, URL, add_contact, change, contacts, said, seen, start, work
from tests.google import FakeGoogle
from tests.reading import add_read, check_all
from tests.test_corrections import change as corrected
from tests.test_corrections import saved
from tests.test_decisions import decide, invoice, manager, org, read, result  # noqa: F401
from tests.test_documents import clerk, error_code, stranger  # noqa: F401
from tests.test_email_drafts import drafted, good, ready  # noqa: F401
from tests.test_google_connection import admin, connect, fake  # noqa: F401
from tests.test_isolation import add_org, add_user

pytestmark = pytest.mark.usefixtures("users")

SEND = "gmail.send"
ALLOWED = frozenset({ADDRESS})


def step(client: TestClient, invoice: str, email: Any, name: str, **body: Any) -> Any:
    path = f"{URL}/{invoice}/emails/{email['id']}/{name}"
    return client.post(path, json=body, headers=csrf(client))


def confirm(client: TestClient, invoice: str, email: Any, **changes: Any) -> Any:
    body = {"version": email["version"], "sha256": email["preview"]["sha256"],
            "numbers_seen": False}  # fmt: skip
    return step(client, invoice, email, "confirm", **{**body, **changes})


def send(client: TestClient, invoice: str, email: Any, **changes: Any) -> Any:
    body = {"sha256": email["preview"]["sha256"], **changes}
    return step(client, invoice, email, "send", **body)


def newest(client: TestClient, invoice: str) -> Any:
    return seen(client, invoice)["emails"][0]


@pytest.fixture
def draft(
    app: FastAPI, ready: str, manager: TestClient, admin: TestClient, fake: FakeGoogle
) -> Any:
    """Google is connected, the address is allowed, and the draft is good."""
    connect(admin)
    app.state.allowed_recipients = ALLOWED
    fake.calls.clear()
    fake.sent.clear()
    return drafted(app, manager, ready)


@pytest.fixture
def confirmed(ready: str, manager: TestClient, draft: Any) -> Any:
    done = confirm(manager, ready, draft)
    assert (done.status_code, done.json()["state"]) == (200, "confirmed"), done.text
    return done.json()


@pytest.fixture
def run(app: FastAPI, fake: FakeGoogle) -> Callable[..., None]:
    """The worker, until nothing is left."""

    def until_empty(allowed: frozenset[str] = ALLOWED) -> None:
        types = worker.job_types(make_ai()[0], fake.google, allowed=allowed)
        for _ in range(20):
            with app.state.engine.begin() as conn:
                conn.execute(text("UPDATE jobs SET run_after = now() WHERE status = 'queued'"))
            if not worker.run_once(app.state.engine, types):
                return
        raise AssertionError("The worker never ends")

    return until_empty


def sent_mail(fake: FakeGoogle) -> Any:
    [raw] = [s["raw"] for c, s in zip(fake.calls, fake.sent, strict=True) if c == SEND]
    return message_from_bytes(base64.urlsafe_b64decode(raw), policy=policy.default)


# ---- The whole way ----


def test_exactly_the_confirmed_email_goes_out(
    app: FastAPI, ready: str, manager: TestClient, fake: FakeGoogle, confirmed: Any,
    run: Callable[..., None], owner_engine: Engine,
) -> None:  # fmt: skip
    before = result(manager, ready)
    assert before["case"]["waiting_for_supplier_since"] is None
    queued = send(manager, ready, confirmed)
    assert (queued.status_code, queued.json()["state"]) == (202, "queued")
    assert fake.count(SEND) == 0  # the request itself never calls Google
    run()
    mail = sent_mail(fake)
    assert (mail["To"], mail["Subject"]) == (ADDRESS, confirmed["subject"])
    assert sorted(name.lower() for name in mail.keys()) == [
        "content-transfer-encoding", "content-type", "mime-version", "subject", "to",
    ]  # fmt: skip
    assert mail.get_content_type() == "text/plain" and not mail.is_multipart()
    assert mail.get_content().replace("\r\n", "\n") == confirmed["preview"]["body"]
    assert "₹" not in mail.as_bytes().decode("ascii")  # any mail server can carry it
    [asked] = [s for c, s in zip(fake.calls, fake.sent, strict=True) if c == "token.refresh"]
    assert asked["scope"] == GMAIL_SEND

    email = newest(manager, ready)
    assert (email["state"], email["error"], email["sent_by"]) == ("sent", None, "Manager")
    after = result(manager, ready)
    assert after["case"]["waiting_for_supplier_since"] == email["sent_at"]
    assert after["next_step"] == {"step": "supplier", "acts": "supplier"}
    for each in (before, after):
        each["case"].pop("waiting_for_supplier_since")
        each.pop("next_step")
    assert after == before  # neither the result nor a decision has changed
    with owner_engine.connect() as conn:
        rows = conn.execute(
            text("SELECT action, after::text FROM audit_events WHERE action LIKE 'email.%'"
                 " ORDER BY created_at, id")
        ).all()  # fmt: skip
        calls = conn.execute(text("SELECT operation, status FROM integration_calls")).all()
    assert [row.action for row in rows] == [
        "email.drafted", "email.confirmed", "email.send_requested", "email.sent",
    ]  # fmt: skip
    for hidden in (ADDRESS, confirmed["subject"], confirmed["text"][:30]):
        assert hidden not in str(rows)
    assert (SEND, "ok") in [tuple(call) for call in calls]


def test_a_clerk_may_send_too(
    app: FastAPI, ready: str, clerk: TestClient, fake: FakeGoogle, draft: Any,
    run: Callable[..., None],
) -> None:  # fmt: skip
    email = newest(clerk, ready)
    assert "Kind regards,\nClerk" in email["preview"]["body"]  # whoever confirms it signs it
    done = confirm(clerk, ready, email).json()
    assert send(clerk, ready, done).status_code == 202
    run()
    assert fake.count(SEND) == 1


# ---- Refused ----


def test_nothing_goes_out_without_a_confirmation(
    ready: str, manager: TestClient, fake: FakeGoogle, draft: Any, run: Callable[..., None]
) -> None:
    refused = send(manager, ready, draft)
    assert (refused.status_code, error_code(refused)) == (409, "not_confirmed")
    run()
    assert fake.count(SEND) == 0


def test_a_change_takes_the_confirmation_away(
    ready: str, manager: TestClient, fake: FakeGoogle, confirmed: Any, run: Callable[..., None]
) -> None:
    changed = change(manager, ready, confirmed, text="Could you please explain this?").json()
    assert changed["state"] == "draft"
    assert error_code(send(manager, ready, confirmed)) == "not_confirmed"
    again = confirm(manager, ready, changed).json()
    old = send(manager, ready, confirmed)  # the other tab still shows the old one
    assert (old.status_code, error_code(old)) == (409, "email_changed")
    run()
    assert fake.count(SEND) == 0 and newest(manager, ready)["state"] == again["state"]


def test_only_what_the_person_saw_is_confirmed(
    ready: str, manager: TestClient, clerk: TestClient, draft: Any
) -> None:
    wrong = confirm(manager, ready, draft, sha256="0" * 64)
    assert (wrong.status_code, error_code(wrong)) == (409, "email_changed")
    # The clerk's own preview is signed by the clerk.
    assert error_code(confirm(clerk, ready, draft)) == "email_changed"
    change(manager, ready, draft, subject="Another subject")
    assert error_code(confirm(manager, ready, draft)) == "email_changed"


def test_a_number_of_the_persons_own_must_be_seen(
    ready: str, manager: TestClient, draft: Any
) -> None:
    changed = change(manager, ready, draft, text="We spoke about 77 units.").json()
    refused = confirm(manager, ready, changed)
    assert (refused.status_code, error_code(refused)) == (409, "numbers_not_seen")
    assert confirm(manager, ready, changed, numbers_seen=True).status_code == 200


def test_an_email_without_a_recipient_cant_be_confirmed(
    ready: str, manager: TestClient, draft: Any
) -> None:
    [own] = manager.get(contacts(manager, ready)).json()["items"]
    manager.delete(f"{contacts(manager, ready)}/{own['id']}", headers=csrf(manager))
    refused = confirm(manager, ready, draft)
    assert (refused.status_code, error_code(refused)) == (409, "no_recipient")


def _remove_address(app: FastAPI, client: TestClient, invoice: str) -> None:
    path = contacts(client, invoice)
    [own] = client.get(path).json()["items"]
    assert client.delete(f"{path}/{own['id']}", headers=csrf(client)).status_code == 200


def _allow_nobody(app: FastAPI, client: TestClient, invoice: str) -> None:
    app.state.allowed_recipients = frozenset()


def _allow_another(app: FastAPI, client: TestClient, invoice: str) -> None:
    app.state.allowed_recipients = frozenset({f"x{ADDRESS}", ADDRESS.partition("@")[2]})


def _disconnect(app: FastAPI, client: TestClient, invoice: str) -> None:
    with app.state.engine.begin() as conn:
        org = conn.scalar(text("SELECT id FROM orgs"))
        conn.execute(text("SELECT set_config('app.org_id', :org, true)"), {"org": str(org)})
        done = conn.execute(text("UPDATE oauth_credentials SET status = 'needs_reconnect'"))
        assert done.rowcount == 1


def _new_receipt(app: FastAPI, client: TestClient, invoice: str) -> None:
    with app.state.engine.connect() as conn:
        org = conn.scalar(text("SELECT id FROM orgs"))
    add_read(app.state.engine, "D04/grn-1", org)


REFUSED = [
    (_remove_address, "address_removed"),
    (_allow_nobody, "address_not_allowed"),
    (_allow_another, "address_not_allowed"),
    (_disconnect, "google_not_connected"),
    (_new_receipt, "out_of_date"),
]


@pytest.mark.parametrize(("happens", "code"), REFUSED)
def test_what_stops_a_confirmed_email(
    app: FastAPI, ready: str, manager: TestClient, fake: FakeGoogle, confirmed: Any,
    run: Callable[..., None], happens: Callable[..., None], code: str,
) -> None:  # fmt: skip
    happens(app, manager, ready)
    assert newest(manager, ready)["cannot_send"] == code
    refused = send(manager, ready, confirmed)
    assert (refused.status_code, error_code(refused)) == (409, code)
    run(app.state.allowed_recipients)
    assert fake.count(SEND) == 0


@pytest.mark.parametrize(("happens", "code"), REFUSED)
def test_the_worker_looks_again_before_it_sends(
    app: FastAPI, ready: str, manager: TestClient, fake: FakeGoogle, confirmed: Any,
    run: Callable[..., None], happens: Callable[..., None], code: str,
) -> None:  # fmt: skip
    assert send(manager, ready, confirmed).status_code == 202
    happens(app, manager, ready)
    run(app.state.allowed_recipients)
    email = newest(manager, ready)
    assert (email["state"], email["error"]) == ("failed", code)
    assert fake.count(SEND) == 0


def test_a_stored_text_that_was_changed_behind_our_back_isnt_sent(
    ready: str, manager: TestClient, fake: FakeGoogle, confirmed: Any, run: Callable[..., None],
    owner_engine: Engine,
) -> None:  # fmt: skip
    send(manager, ready, confirmed)
    with owner_engine.begin() as conn:
        conn.execute(text("UPDATE email_messages SET body = body || 'More'"))
    run()
    email = newest(manager, ready)
    assert (email["state"], email["error"], fake.count(SEND)) == ("failed", "email_changed", 0)


@pytest.mark.parametrize("name", ["confirm", "send", "settle"])
def test_an_admin_an_app_and_another_client_are_refused(
    app: FastAPI, ready: str, confirmed: Any, admin: TestClient, name: str, fake: FakeGoogle,
    owner_engine: Engine, use_key: Callable[..., Any], client: TestClient, org: UUID,
) -> None:  # fmt: skip
    body = {
        "confirm": {"version": 1, "sha256": "0" * 64, "numbers_seen": True},
        "send": {"sha256": confirmed["preview"]["sha256"]},
        "settle": {"version": 1, "was_sent": True},
    }[name]
    refused = step(admin, ready, confirmed, name, **body)
    assert (refused.status_code, error_code(refused)) == (403, "forbidden")
    use_key(org)
    path = f"{URL}/{ready}/emails/{confirmed['id']}/{name}"
    by_app = client.post(path, json=body, headers=as_app())
    assert (by_app.status_code, error_code(by_app)) == (403, "human_required")
    other = add_org(owner_engine, "Other client")
    add_user(owner_engine, other, "their_manager", role=Role.MANAGER)
    with TestClient(app) as theirs:
        log_in(theirs, "their_manager")
        assert step(theirs, ready, confirmed, name, **body).status_code == 404
    assert fake.count(SEND) == 0


def test_an_email_of_another_invoice_isnt_found(
    app: FastAPI, org: UUID, ready: str, manager: TestClient, confirmed: Any
) -> None:
    other = read(app, org, "D08/po", "D08/invoice")
    assert send(manager, other, confirmed).status_code == 404
    assert send(manager, ready, {**confirmed, "id": str(uuid4())}).status_code == 404


def test_the_permission_for_gmail_is_missing(
    ready: str, manager: TestClient, fake: FakeGoogle, confirmed: Any, run: Callable[..., None]
) -> None:
    send(manager, ready, confirmed)
    fake.failures = [(400, {"error": "invalid_scope"})]
    run()
    email = newest(manager, ready)
    assert (email["state"], email["error"]) == ("failed", "no_gmail_permission")
    assert fake.count(SEND) == 0


# ---- One email, whatever happens ----


def test_two_clicks_send_one_email(
    ready: str, manager: TestClient, fake: FakeGoogle, confirmed: Any, run: Callable[..., None]
) -> None:
    with ThreadPoolExecutor() as pool:
        answers = list(pool.map(lambda _: send(manager, ready, confirmed), range(4)))
    assert {answer.status_code for answer in answers} == {202}
    run()
    late = send(manager, ready, confirmed)  # a tab that still shows the button
    assert (late.status_code, late.json()["state"]) == (202, "sent")
    run()
    assert fake.count(SEND) == 1


def test_two_workers_send_one_email(
    app: FastAPI, ready: str, manager: TestClient, fake: FakeGoogle, confirmed: Any,
    owner_engine: Engine,
) -> None:  # fmt: skip
    """The second one takes the job because the first was too slow, while Gmail is being called."""
    send(manager, ready, confirmed)
    types = worker.job_types(make_ai()[0], fake.google, allowed=ALLOWED)
    seen_states: list[str] = []

    def second(operation: str) -> None:
        if operation != SEND or seen_states:
            return
        seen_states.append(newest(manager, ready)["state"])
        with owner_engine.begin() as conn:
            conn.execute(text("UPDATE jobs SET locked_until = now() - interval '1 minute'"
                              " WHERE status = 'running'"))  # fmt: skip
        assert worker.run_once(app.state.engine, types)

    fake.before = second
    worker.run_once(app.state.engine, types)
    assert seen_states == ["sending"]  # saved before Gmail is called
    assert fake.count(SEND) == 1
    assert newest(manager, ready)["state"] == "unknown"  # a person looks


def test_a_slow_worker_doesnt_send_after_another_one(
    app: FastAPI, ready: str, manager: TestClient, fake: FakeGoogle, confirmed: Any,
    owner_engine: Engine,
) -> None:  # fmt: skip
    send(manager, ready, confirmed)
    types = worker.job_types(make_ai()[0], fake.google, allowed=ALLOWED)

    def second(operation: str) -> None:
        if fake.count("token.refresh") == 1 and operation == "token.refresh":
            with owner_engine.begin() as conn:
                conn.execute(text("UPDATE jobs SET locked_until = now() - interval '1 minute'"
                                  " WHERE status = 'running'"))  # fmt: skip
            assert worker.run_once(app.state.engine, types)

    fake.before = second
    worker.run_once(app.state.engine, types)
    assert fake.count(SEND) == 1 and newest(manager, ready)["state"] == "sent"


REQUEST = httpx2.Request("POST", "https://gmail.googleapis.com")


@pytest.mark.parametrize(
    "failure",
    [httpx2.ConnectError("no", request=REQUEST), httpx2.ConnectTimeout("no", request=REQUEST)],
)
def test_a_connection_that_never_opened_is_a_failure_and_may_be_tried_again(
    ready: str, manager: TestClient, fake: FakeGoogle, confirmed: Any, run: Callable[..., None],
    failure: Exception,
) -> None:  # fmt: skip
    send(manager, ready, confirmed)
    fake.failures = [None, failure]
    run()
    email = newest(manager, ready)
    assert (email["state"], email["error"]) == ("failed", "no_connection")
    assert fake.count(SEND) == 1  # nothing tries again by itself
    assert send(manager, ready, email).status_code == 202
    run()
    assert newest(manager, ready)["state"] == "sent"


@pytest.mark.parametrize(
    ("failure", "error"),
    [
        (httpx2.ReadTimeout("lost", request=REQUEST), "no_answer"),
        (httpx2.WriteError("lost", request=REQUEST), "no_answer"),
        (httpx2.RemoteProtocolError("lost", request=REQUEST), "no_answer"),
        (503, "no_answer"),
        (429, "no_answer"),
        (400, "refused_by_google"),
        ((403, {"error": {"details": [{"reason": "SERVICE_DISABLED"}]}}), "gmail_api_disabled"),
        (RuntimeError("a fault of ours"), "worker_stopped"),
    ],
)
def test_anything_after_that_is_unknown_and_never_sent_again(
    ready: str, manager: TestClient, fake: FakeGoogle, confirmed: Any, run: Callable[..., None],
    failure: Any, error: str,
) -> None:  # fmt: skip
    send(manager, ready, confirmed)
    fake.failures = [None, failure]
    run()
    run()
    email = newest(manager, ready)
    assert (email["state"], email["error"], fake.count(SEND)) == ("unknown", error, 1)
    refused = send(manager, ready, email)
    assert (refused.status_code, error_code(refused)) == (409, "maybe_sent")
    assert error_code(change(manager, ready, email, text="Again")) == "not_editable"
    assert start(manager, ready).json()["id"] == email["id"]  # and no second draft beside it
    run()
    assert fake.count(SEND) == 1


def test_an_answer_that_got_lost_is_unknown(
    ready: str, manager: TestClient, fake: FakeGoogle, confirmed: Any, run: Callable[..., None]
) -> None:
    send(manager, ready, confirmed)
    fake.lose_response_of = SEND
    run()
    assert (newest(manager, ready)["state"], fake.count(SEND)) == ("unknown", 1)


@pytest.mark.parametrize("last_attempt", [False, True])
def test_a_crash_while_sending_is_unknown(
    app: FastAPI, ready: str, manager: TestClient, fake: FakeGoogle, confirmed: Any,
    run: Callable[..., None], owner_engine: Engine, last_attempt: bool,
) -> None:  # fmt: skip
    send(manager, ready, confirmed)

    class Killed(BaseException):
        """Like a power cut: nothing of ours runs any more."""

    def cut(operation: str) -> None:
        if operation == SEND:
            raise Killed

    fake.before = cut
    with pytest.raises(Killed):
        run()
    fake.before = lambda _: None
    with owner_engine.begin() as conn:
        conn.execute(text("UPDATE jobs SET locked_until = now() - interval '1 minute'"
                          " WHERE status = 'running'"))  # fmt: skip
        if last_attempt:
            conn.execute(text("UPDATE jobs SET max_attempts = attempts WHERE status = 'running'"))
    run()
    email = newest(manager, ready)
    assert (email["state"], email["error"]) == ("unknown", "worker_stopped")
    assert fake.count(SEND) == 1


def test_goods_that_arrive_after_the_email_end_the_waiting(
    app: FastAPI, ready: str, org: UUID, manager: TestClient, confirmed: Any,
    run: Callable[..., None],
) -> None:  # fmt: skip
    """The invoice matches then and can be cleared, so nobody waits for the supplier any more."""

    def seen() -> tuple[str, str, bool]:
        [row] = manager.get(URL, params={"doc_type": "invoice"}).json()["items"]
        case = result(manager, ready)["case"]
        return case["status"], row["step"], case["waiting_for_supplier_since"] is not None

    assert seen() == ("open", "decide", False)
    send(manager, ready, confirmed)
    assert seen() == ("open", "decide", False)  # only queued
    run()
    assert seen() == ("open", "supplier", True)
    read(app, org, "D04/grn-1")  # another receipt, for more of the goods
    assert result(manager, ready)["run"]["outcome"] == "MATCHED"
    assert seen() == ("open", "clear", False)


# ---- A person finds out ----


@pytest.fixture
def unknown(
    ready: str, manager: TestClient, fake: FakeGoogle, confirmed: Any, run: Callable[..., None]
) -> Any:
    send(manager, ready, confirmed)
    fake.lose_response_of = SEND
    run()
    return newest(manager, ready)


def test_it_was_sent(ready: str, manager: TestClient, unknown: Any, owner_engine: Engine) -> None:
    done = step(manager, ready, unknown, "settle", version=unknown["version"], was_sent=True)
    assert (done.status_code, done.json()["state"]) == (200, "sent")
    assert done.json()["sent_at"] and result(manager, ready)["case"]["waiting_for_supplier_since"]
    again = step(manager, ready, unknown, "settle", version=unknown["version"], was_sent=False)
    assert (again.status_code, error_code(again)) == (409, "not_unknown")
    with owner_engine.connect() as conn:
        row = conn.execute(
            text("SELECT after FROM audit_events WHERE action = 'email.settled'")
        ).one()
    assert row.after["was_sent"] is True


def test_it_wasnt_sent_and_goes_out_after_a_new_click(
    ready: str, manager: TestClient, unknown: Any, fake: FakeGoogle, run: Callable[..., None]
) -> None:
    done = step(manager, ready, unknown, "settle", version=unknown["version"], was_sent=False)
    assert (done.json()["state"], done.json()["error"]) == ("failed", "not_sent")
    run()
    assert fake.count(SEND) == 1
    assert send(manager, ready, done.json()).status_code == 202
    run()
    assert (newest(manager, ready)["state"], fake.count(SEND)) == ("sent", 2)


def test_a_second_email_about_the_same_result_is_asked_for(
    app: FastAPI, ready: str, manager: TestClient, fake: FakeGoogle, confirmed: Any,
    run: Callable[..., None],
) -> None:  # fmt: skip
    send(manager, ready, confirmed)
    run()
    start(manager, ready)
    work(app.state.engine, said(good(manager, ready)))
    second = newest(manager, ready)
    assert second["id"] != confirmed["id"] and second["reference"] != confirmed["reference"]
    second = confirm(manager, ready, second).json()
    asked = send(manager, ready, second)
    assert (asked.status_code, error_code(asked)) == (409, "already_sent")
    assert send(manager, ready, second, send_another=True).status_code == 202
    run()
    assert fake.count(SEND) == 2


def _after_a_new_check(app: FastAPI, client: TestClient, invoice: str) -> Any:
    """The quantity is corrected, the invoice is checked again, and a new email is confirmed."""
    old = seen(client, invoice)["run_id"]
    saved(app, client, invoice, corrected("qty", "110", row=1))
    assert seen(client, invoice)["run_id"] != old
    assert start(client, invoice).status_code == 202
    work(app.state.engine, said(good(client, invoice).replace("120", "110")))
    done = confirm(client, invoice, newest(client, invoice))
    assert done.status_code == 200, done.text
    return done.json()


def test_a_second_email_about_a_newer_result_is_asked_for_too(
    app: FastAPI, ready: str, manager: TestClient, fake: FakeGoogle, confirmed: Any,
    run: Callable[..., None],
) -> None:  # fmt: skip
    assert not confirmed["sent_before"]
    send(manager, ready, confirmed)
    run()
    second = _after_a_new_check(app, manager, ready)
    assert (second["sent_before"], second["settle_first"]) == (True, False)
    asked = send(manager, ready, second)
    assert (asked.status_code, error_code(asked)) == (409, "already_sent")
    assert "about this invoice" in asked.json()["error"]["message"]
    assert send(manager, ready, second, send_another=True).status_code == 202
    run()
    assert (newest(manager, ready)["state"], fake.count(SEND)) == ("sent", 2)


def test_an_unknown_email_must_be_settled_before_one_about_a_newer_result(
    app: FastAPI, ready: str, manager: TestClient, fake: FakeGoogle, unknown: Any,
    run: Callable[..., None],
) -> None:  # fmt: skip
    second = _after_a_new_check(app, manager, ready)
    assert (second["sent_before"], second["settle_first"]) == (False, True)
    for another in (False, True):  # a tick isn't enough
        refused = send(manager, ready, second, send_another=another)
        assert (refused.status_code, error_code(refused)) == (409, "maybe_sent")
    old = next(e for e in seen(manager, ready)["emails"] if e["id"] == unknown["id"])
    done = step(manager, ready, old, "settle", version=old["version"], was_sent=False)
    assert done.status_code == 200
    assert send(manager, ready, second).status_code == 202
    run()
    assert (newest(manager, ready)["state"], fake.count(SEND)) == ("sent", 2)


@pytest.mark.parametrize("state", ["queued", "sending"])
def test_one_on_its_way_stops_one_about_a_newer_result(
    app: FastAPI, ready: str, manager: TestClient, unknown: Any, owner_engine: Engine, state: str
) -> None:
    second = _after_a_new_check(app, manager, ready)
    with owner_engine.begin() as conn:
        conn.execute(
            text("UPDATE email_messages SET state = :state, error = NULL WHERE id = :id"),
            {"state": state, "id": unknown["id"]},
        )
    refused = send(manager, ready, second)
    assert (refused.status_code, error_code(refused)) == (409, "maybe_sent")


def test_two_emails_of_one_invoice_wait_for_each_other(
    app: FastAPI, ready: str, manager: TestClient, confirmed: Any, owner_engine: Engine
) -> None:
    """While one request holds the invoice, another can't read the states of its emails."""
    with ThreadPoolExecutor() as pool:
        with owner_engine.begin() as conn:
            conn.execute(text("SELECT 1 FROM invoices FOR NO KEY UPDATE"))
            waiting = pool.submit(send, manager, ready, confirmed)
            with pytest.raises(TimeoutError):
                waiting.result(timeout=1)
        assert waiting.result(timeout=20).status_code == 202


# ---- An invoice that was decided ----


def test_a_decided_invoice_whose_result_is_still_true_may_have_an_email(
    ready: str, manager: TestClient, fake: FakeGoogle, confirmed: Any, run: Callable[..., None]
) -> None:
    assert decide(manager, ready).status_code == 201
    assert seen(manager, ready)["cannot_write"] is None
    assert send(manager, ready, confirmed).status_code == 202
    run()
    assert (newest(manager, ready)["state"], fake.count(SEND)) == ("sent", 1)


def test_a_decided_invoice_that_has_changed_since_never_waits_for_a_new_result(
    app: FastAPI, ready: str, manager: TestClient, fake: FakeGoogle, confirmed: Any,
    run: Callable[..., None],
) -> None:  # fmt: skip
    code = "decided_and_changed"
    assert decide(manager, ready).status_code == 201
    _new_receipt(app, manager, ready)
    check_all(app.state.engine)  # it checks everything but this invoice
    found = seen(manager, ready)
    assert (found["cannot_write"], found["emails"][0]["cannot_send"]) == (code, code)
    for refused in (
        send(manager, ready, confirmed),
        change(manager, ready, confirmed, request="explain"),
    ):
        assert (refused.status_code, error_code(refused)) == (409, code)
        assert "contact the supplier yourself" in refused.json()["error"]["message"]
    run()
    assert fake.count(SEND) == 0


def test_a_decided_invoice_that_has_changed_since_gets_no_draft(
    app: FastAPI, ready: str, manager: TestClient
) -> None:
    assert decide(manager, ready).status_code == 201
    _new_receipt(app, manager, ready)
    check_all(app.state.engine)
    refused = start(manager, ready)
    assert (refused.status_code, error_code(refused)) == (409, "decided_and_changed")
    assert seen(manager, ready)["emails"] == []


# ---- Small things ----


def test_nothing_of_the_email_is_logged(
    ready: str, manager: TestClient, fake: FakeGoogle, confirmed: Any, run: Callable[..., None],
    capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    configure_logging("DEBUG")
    send(manager, ready, confirmed)
    fake.failures = [None, 400]
    run()
    logged = capsys.readouterr().out
    assert SEND in logged
    for hidden in (ADDRESS, "kalpanik", confirmed["subject"], confirmed["text"][:30]):
        assert hidden not in logged


def test_the_list_of_allowed_addresses() -> None:
    def allowed(value: str) -> frozenset[str]:
        return EmailSettings(_env_file=None, email_allowed_recipients=value).allowed

    assert EmailSettings(_env_file=None).allowed == frozenset()
    assert allowed(" , ") == frozenset()
    assert allowed("A@b.example, c@d.example") == {"a@b.example", "c@d.example"}
    assert "x@b.example" not in allowed("*@b.example")


def test_a_message_with_a_line_break_cant_be_made() -> None:
    for to, subject in (("a@b.example", "A\nBcc: c@d.example"), ("a@b.example\nCc: x", "A")):
        with pytest.raises(ValueError):
            sending.message(to, subject, "x")
    assert write.sha256("a", "b", "c") != write.sha256("a", "bc", "")


def test_a_new_result_ends_an_old_email(
    app: FastAPI, ready: str, manager: TestClient, confirmed: Any
) -> None:
    _new_receipt(app, manager, ready)
    check_all(app.state.engine)
    email = newest(manager, ready)
    assert email["out_of_date"] and email["cannot_send"] == "out_of_date"
    assert add_contact(manager, ready).status_code == 201
