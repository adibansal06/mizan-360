"""The result of an invoice over the API, and a person's hold or reject (policy, section 6)."""

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from mizan import worker
from mizan.ai import Ai
from mizan.models import Approval, AuditEvent, Case, ReconciliationRun
from mizan.policy import Role
from tests.ai import make_ai
from tests.conftest import as_app, csrf, log_in
from tests.gold import pdf_bytes
from tests.reading import add_read, check_all
from tests.test_documents import (  # noqa: F401 - fixtures
    URL,
    clerk,
    count,
    error_code,
    stranger,
    upload,
)
from tests.test_runs import add_policy, vendor_confirmed  # noqa: F401 - a fixture

pytestmark = pytest.mark.usefixtures("users")


@pytest.fixture
def org(app: FastAPI, users: dict[Role, UUID], owner_engine: Engine) -> UUID:
    with owner_engine.connect() as conn:
        found: UUID = conn.scalars(text("SELECT id FROM orgs")).one()
    add_policy(app.state.engine, found)
    return found


@pytest.fixture
def manager(app: FastAPI) -> TestClient:
    browser = TestClient(app)
    log_in(browser, "manager")
    return browser


def read(app: FastAPI, org: UUID, *names: str) -> str:
    """Made-up perfect answers. Gives the last document's id."""
    documents = [add_read(app.state.engine, name, org) for name in names]
    check_all(app.state.engine)
    return str(documents[-1])


@pytest.fixture
def invoice(app: FastAPI, org: UUID) -> str:
    """D04: 120 invoiced, 100 accepted."""
    return read(app, org, "D04/po", "D04/grn-1", "D04/invoice")


def result(client: TestClient, invoice: str) -> Any:
    response = client.get(f"{URL}/{invoice}/result")
    assert response.status_code == 200, response.text
    return response.json()


def decide(client: TestClient, invoice: str, **changes: Any) -> Any:
    headers = changes.pop("headers", None) or csrf(client)
    body = {"decision": "reject", "reason": "Billed 20 too many", **changes}
    if "run_id" not in body:
        body["run_id"] = result(client, invoice)["run"]["id"]
    return client.post(f"{URL}/{invoice}/decisions", json=body, headers=headers)


# ---- The result ----


def test_the_result_explains_itself(invoice: str, manager: TestClient) -> None:
    found = result(manager, invoice)
    run = found["run"]
    assert (run["outcome"], run["run_no"], run["policy_version"]) == ("MISMATCH", 1, 1)
    assert run["limits"]["price_abs"] == "50.00"
    assert run["not_checked"] == ["VENDOR_CONSISTENCY"]  # the vendor is only new
    assert [(r["outcome"], r["rule"], r["code"], r["line"]) for r in run["reasons"]] == [
        ("MISMATCH", "QTY_VS_RECEIVED", None, 1),
        ("NEEDS_REVIEW", None, "vendor_unconfirmed", None),
    ]
    first = run["reasons"][0]
    assert Decimal(first["difference"]) == 20 and isinstance(first["difference"], str)
    assert "120 invoiced, but only 100 accepted" in first["sentence"]
    line = run["lines"][0]
    assert [Decimal(line[name]) for name in ("ordered", "accepted", "invoiced")] == [120, 100, 120]
    assert isinstance(line["order_price"], str)
    assert (line["description"], line["mode"]) != (None, None)
    assert run["order"]["number"] == "NIS-PO-2318"
    assert len(line["receipts"]) == 1
    assert (found["case"]["status"], found["decisions"]) == ("open", [])


def test_an_invoice_that_was_not_checked_yet(
    app: FastAPI,
    org: UUID,
    clerk: TestClient,  # noqa: F811
) -> None:
    document = str(add_read(app.state.engine, "D04/invoice", org))
    assert result(clerk, document) == {
        "next_step": {"step": "reading", "acts": "nobody"},
        "run": None, "case": None, "decisions": [], "by_people": [],
        "options": [], "proposed_difference": None, "sync": None,
    }  # fmt: skip
    assert clerk.get(f"{URL}/{document}").json()["check_status"] == "waiting"
    check_all(app.state.engine)
    assert clerk.get(f"{URL}/{document}").json()["check_status"] == "done"


def test_only_invoices_have_a_result(
    app: FastAPI,
    org: UUID,
    clerk: TestClient,  # noqa: F811
) -> None:
    order = read(app, org, "D04/po")
    response = clerk.get(f"{URL}/{order}/result")
    assert (response.status_code, error_code(response)) == (404, "not_an_invoice")


# ---- Hold and reject ----


def test_reject(
    invoice: str, manager: TestClient, owner_engine: Engine, users: dict[Role, UUID]
) -> None:
    response = decide(manager, invoice, reason="  Billed 20 too many ")
    assert response.status_code == 201, response.text
    saved = response.json()
    assert (saved["decision"], saved["reason"]) == ("reject", "Billed 20 too many")
    assert saved["decided_by"] == "Manager"
    found = result(manager, invoice)
    assert (found["case"]["status"], found["decisions"]) == ("decided", [saved])
    with Session(owner_engine) as db:
        event = db.scalars(select(AuditEvent).where(AuditEvent.entity_type == "invoice")).one()
        assert (event.action, event.actor_user_id) == ("invoice.reject", users[Role.MANAGER])
        assert event.after == {"run_id": found["run"]["id"], "outcome": "MISMATCH"}


def test_hold_leaves_the_case_open_and_can_be_followed_by_a_reject(
    invoice: str, manager: TestClient
) -> None:
    assert decide(manager, invoice, decision="hold", reason="Waiting").status_code == 201
    assert result(manager, invoice)["case"]["status"] == "open"
    again = decide(manager, invoice, decision="hold", reason="Waiting")
    assert (again.status_code, error_code(again)) == (409, "already_on_hold")
    assert decide(manager, invoice).status_code == 201
    assert [d["decision"] for d in result(manager, invoice)["decisions"]] == ["hold", "reject"]


@pytest.mark.parametrize("decision", ["reject", "hold"])
def test_nothing_can_follow_a_reject(invoice: str, manager: TestClient, decision: str) -> None:
    assert decide(manager, invoice).status_code == 201
    second = decide(manager, invoice, decision=decision)
    assert (second.status_code, error_code(second)) == (409, "already_rejected")


def test_two_rejects_at_the_same_moment(
    app: FastAPI, invoice: str, manager: TestClient, owner_engine: Engine
) -> None:
    browsers = [manager, TestClient(app)]
    log_in(browsers[1], "manager")
    with ThreadPoolExecutor(2) as pool:
        done = [pool.submit(decide, browser, invoice) for browser in browsers]
        assert sorted(future.result(timeout=30).status_code for future in done) == [201, 409]
    assert count(owner_engine, "approvals") == 1


def test_a_decision_on_an_old_result_is_refused(
    app: FastAPI, org: UUID, manager: TestClient, owner_engine: Engine
) -> None:
    waiting = read(app, org, "D06/po", "D06/invoice")
    seen = result(manager, waiting)["run"]
    assert seen["outcome"] == "INCOMPLETE"
    read(app, org, "D06/grn-1")
    refused = decide(manager, waiting, run_id=seen["id"])
    assert (refused.status_code, error_code(refused)) == (409, "newer_result")
    assert count(owner_engine, "approvals") == 0
    for other in (str(uuid4()), result(manager, read(app, org, "D04/invoice"))["run"]["id"]):
        assert error_code(decide(manager, waiting, run_id=other)) == "newer_result"
    assert decide(manager, waiting).status_code == 201


def test_a_rejected_invoice_is_not_checked_again_and_no_longer_counts(
    app: FastAPI, org: UUID, manager: TestClient, owner_engine: Engine
) -> None:
    """D13: with the first invoice rejected, the second one fits."""
    first = read(app, org, "D13/po", "D13/grn-1", "D13/invoice-1")
    assert decide(manager, first).status_code == 201
    second = read(app, org, "D13/invoice-2")
    assert {r["code"] for r in result(manager, second)["run"]["reasons"]} == {"vendor_unconfirmed"}
    assert result(manager, first)["run"]["run_no"] == 1


def test_a_held_invoice_is_still_checked_again(
    app: FastAPI, org: UUID, manager: TestClient
) -> None:
    waiting = read(app, org, "D06/po", "D06/invoice")
    assert decide(manager, waiting, decision="hold").status_code == 201
    read(app, org, "D06/grn-1")
    assert result(manager, waiting)["run"]["run_no"] == 2
    assert decide(manager, waiting, decision="hold").status_code == 201  # a new result


@pytest.mark.parametrize(("decision", "status"), [("hold", "open"), ("reject", "decided")])
def test_a_matched_invoice_can_be_held_or_rejected(
    app: FastAPI,
    org: UUID,
    manager: TestClient,
    vendor_confirmed: None,  # noqa: F811
    decision: str,
    status: str,
) -> None:
    matched = read(app, org, "D01/po", "D01/grn-1", "D01/invoice")
    found = result(manager, matched)
    assert (found["run"]["outcome"], found["case"]) == ("MATCHED", None)
    assert decide(manager, matched, decision=decision).status_code == 201
    assert result(manager, matched)["case"]["status"] == status


@pytest.mark.parametrize(
    "wrong",
    [
        {"reason": ""}, {"reason": "   "}, {"reason": "x" * 1001}, {"reason": "a\0b"},
        {"reason": None}, {"decision": "paid"}, {"approved_amount": "1.00"}, {"basis": "x"},
        {"run_id": "x"}, {"extra": "x"},
    ],
)  # fmt: skip
def test_a_reject_needs_a_reason_and_nothing_else(
    invoice: str, manager: TestClient, owner_engine: Engine, wrong: dict[str, Any]
) -> None:
    assert decide(manager, invoice, **wrong).status_code == 422
    assert count(owner_engine, "approvals") == 0


def test_g4_a_decision_still_saves_when_the_ai_budget_is_used_up(
    app: FastAPI, invoice: str, manager: TestClient
) -> None:
    stuck = upload(manager, pdf_bytes("D01/invoice")).json()["document"]["id"]
    ai: Ai = make_ai(daily_budget=Decimal(0))[0]
    while worker.run_once(app.state.engine, worker.job_types(ai)):
        pass
    assert manager.get(f"{URL}/{stuck}").json()["failure_reason"] == "budget_exceeded"
    assert decide(manager, invoice).status_code == 201


# ---- Who may ----


def test_only_a_finance_manager_of_the_same_client_decides(
    app: FastAPI,
    invoice: str,
    org: UUID,
    clerk: TestClient,  # noqa: F811
    stranger: TestClient,  # noqa: F811
    owner_engine: Engine,
    use_key: Any,
) -> None:
    run = result(clerk, invoice)["run"]["id"]
    assert error_code(decide(clerk, invoice, run_id=run)) == "forbidden"
    with owner_engine.begin() as conn:  # a manager there, so only the client differs
        conn.execute(text("UPDATE users SET role = 'manager' WHERE username = 'stranger'"))
    assert decide(stranger, invoice, run_id=run).status_code == 404
    assert stranger.get(f"{URL}/{invoice}/result").status_code == 404
    use_key(org)
    app_client = TestClient(app)
    refused = decide(app_client, invoice, run_id=run, headers=as_app())
    assert (refused.status_code, error_code(refused)) == (403, "human_required")
    assert app_client.get(f"{URL}/{invoice}/result", headers=as_app()).status_code == 200
    with Session(owner_engine) as db:
        assert db.scalars(select(Approval)).all() == []
        assert db.scalars(select(Case.status)).all() == ["open"]


# ---- A check that failed ----


def test_a_failed_check_is_shown_and_can_be_retried(
    app: FastAPI,
    clerk: TestClient,  # noqa: F811
    owner_engine: Engine,
) -> None:
    """Here the client has no policy yet. The document itself was read, so it isn't `failed`."""
    with owner_engine.connect() as conn:
        org = conn.scalars(text("SELECT id FROM orgs")).one()
    document = read(app, org, "D04/invoice")
    found = clerk.get(f"{URL}/{document}").json()
    assert (found["status"], found["check_status"]) == ("extracted", "failed")
    add_policy(app.state.engine, org)
    retry = clerk.post(f"{URL}/{document}/retry", headers=csrf(clerk))
    assert (retry.status_code, retry.json()["status"]) == (202, "extracted")
    check_all(app.state.engine)
    assert clerk.get(f"{URL}/{document}").json()["check_status"] == "done"
    assert result(clerk, document)["run"]["outcome"] == "HOLD"
    again = clerk.post(f"{URL}/{document}/retry", headers=csrf(clerk))
    assert error_code(again) == "not_failed"


def test_the_database_itself_refuses_a_second_reject_and_an_approval(
    invoice: str, manager: TestClient, owner_engine: Engine
) -> None:
    decide(manager, invoice)
    with Session(owner_engine) as db:
        first = db.scalars(select(Approval)).one()
        values = {
            name: getattr(first, name)
            for name in ("org_id", "case_id", "invoice_id", "run_id", "reason", "decided_by")
        }
        assert db.get(ReconciliationRun, first.run_id)
    for decision in ("reject", "approve_as_invoiced"):
        with Session(owner_engine) as db, pytest.raises(IntegrityError):
            db.add(Approval(decision=decision, **values))
            db.flush()
