"""The ways to pay for the same goods twice, or for something that changed (policy, section 6)."""

from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from mizan.models import Approval, Case, Invoice
from mizan.policy import Role
from mizan.reconciliation import runs
from tests.gold import perfect_answer
from tests.reading import add_read, check_all
from tests.test_corrections import change, saved, send
from tests.test_decisions import decide, manager, org, read, result  # noqa: F401 - fixtures
from tests.test_documents import count, error_code
from tests.test_vendors import confirmed

pytestmark = pytest.mark.usefixtures("users")
# ruff: noqa: F811 - fixtures of other modules

PAID = ["cleared", "approve_as_invoiced", "approve_with_adjustment"]


def as_saved(owner: Engine, document: str, person: UUID, decision: str, **changes: Any) -> None:
    """A decision straight into the database, with everything that its rules ask for."""
    fits = changes.pop("fits", False)
    with Session(owner) as db, db.begin():
        invoice = db.scalars(select(Invoice).where(Invoice.document_id == UUID(document))).one()
        run = runs.current(db, invoice.id)
        assert run is not None
        if fits and decision != "cleared":  # a matched invoice is cleared, never approved
            run.outcome = "MISMATCH"
            db.flush()
        case = db.scalar(select(Case).where(Case.invoice_id == invoice.id))
        if case is None:
            case = Case(org_id=invoice.org_id, invoice_id=invoice.id)
            db.add(case)
            db.flush()
        total = invoice.grand_total
        values: dict[str, Any] = {
            "org_id": invoice.org_id, "case_id": case.id, "invoice_id": invoice.id,
            "run_id": run.id, "outcome": run.outcome, "decision": decision, "decided_by": person,
            "reason": None if decision == "cleared" else "x",
        }  # fmt: skip
        if decision in PAID:
            values |= {"invoice_total": total, "approved_amount": total}
        if decision == "approve_with_adjustment":
            values |= {"reason_code": "other", "basis": "x"}
        db.add(Approval(**{**values, **changes}))
        case.status, case.closed_because = "decided", None


# ---- 1. A paid invoice always counts, whatever its date ----


def test_an_earlier_dated_invoice_that_arrives_after_a_paid_one(
    app: FastAPI, org: UUID, manager: TestClient, owner_engine: Engine, users: dict[Role, UUID]
) -> None:
    """D13: the second invoice alone fits, and the first one is dated before it."""
    late = read(app, org, "D13/po", "D13/grn-1", "D13/invoice-2")
    confirmed(app, manager, late)
    as_saved(owner_engine, late, users[Role.MANAGER], "approve_as_invoiced", fits=True)
    early = read(app, org, "D13/invoice-1")
    run = result(manager, early)["run"]
    assert run["outcome"] == "MISMATCH"
    assert "QTY_VS_RECEIVED" in {reason["rule"] for reason in run["reasons"]}
    assert max(Decimal(line["invoiced_before"]) for line in run["lines"]) > 0


def test_a_paid_invoice_keeps_the_result_it_was_paid_on(
    app: FastAPI, org: UUID, manager: TestClient, owner_engine: Engine, users: dict[Role, UUID]
) -> None:
    first = read(app, org, "D13/po", "D13/grn-1", "D13/invoice-1")
    confirmed(app, manager, first)
    before = result(manager, first)["run"]
    as_saved(owner_engine, first, users[Role.MANAGER], "cleared")
    second = read(app, org, "D13/invoice-2")
    assert result(manager, second)["run"]["outcome"] == "MISMATCH"
    assert result(manager, first)["run"] == before
    assert result(manager, first)["case"]["status"] == "decided"


# ---- 2. Look again, in the transaction that saves the decision ----


@pytest.mark.parametrize("decision", ["cleared", "hold"])
def test_a_copy_on_another_order_that_nobody_has_checked_yet(
    app: FastAPI, org: UUID, manager: TestClient, owner_engine: Engine, decision: str
) -> None:
    """The original was uploaded first but read last, and names no order. So no check of this
    order is waiting, and only looking again finds it."""
    copy = read(app, org, "D18/po", "D18/grn-1", "D18/invoice-2")
    confirmed(app, manager, copy)
    seen = result(manager, copy)["run"]
    assert "duplicate" not in {reason["code"] for reason in seen["reasons"]}
    answer = perfect_answer("D18/invoice-1")
    answer["po_reference"] = {"raw_text": "", "page": 0, "evidence": "",
                              "null_reason": "not_present"}  # fmt: skip
    original = add_read(app.state.engine, "D18/invoice-1", org, answer)
    vendor = "(SELECT vendor_id FROM documents WHERE id = :copy)"
    with owner_engine.begin() as conn:
        conn.execute(
            text(
                f"UPDATE documents SET vendor_id = {vendor}, vendor_linked_via = 'gstin',"  # noqa: S608
                " vendor_linked_at = now(), created_at = created_at - interval '1 day'"
                " WHERE id = :original"
            ),
            {"copy": copy, "original": original},
        )
        conn.execute(text("DELETE FROM jobs WHERE status = 'queued'"))
    refused = decide(manager, copy, run_id=seen["id"], decision=decision)
    assert (refused.status_code, error_code(refused)) == (409, "check_waiting")
    assert count(owner_engine, "approvals") == 0
    check_all(app.state.engine)  # the refusal has asked for a new check
    now = result(manager, copy)["run"]
    assert (now["outcome"], now["run_no"]) == ("HOLD", seen["run_no"] + 1)


def test_after_a_final_decision_the_others_are_checked_again(
    app: FastAPI, org: UUID, manager: TestClient
) -> None:
    """D13: with the first one rejected, the second one fits."""
    first = read(app, org, "D13/po", "D13/grn-1", "D13/invoice-1")
    confirmed(app, manager, first)
    second = read(app, org, "D13/invoice-2")
    assert result(manager, second)["run"]["outcome"] == "MISMATCH"
    assert decide(manager, first).status_code == 201
    check_all(app.state.engine)
    assert result(manager, second)["run"]["outcome"] == "MATCHED"


# ---- 4. Nothing under a paid invoice can be corrected ----


@pytest.mark.parametrize("decision", PAID)
def test_a_paid_invoice_and_its_documents_cannot_be_corrected(
    app: FastAPI, org: UUID, manager: TestClient, owner_engine: Engine, users: dict[Role, UUID],
    decision: str,
) -> None:  # fmt: skip
    order, receipt = read(app, org, "D01/po"), read(app, org, "D01/grn-1")
    invoice = read(app, org, "D01/invoice")
    confirmed(app, manager, invoice)
    # Another order and its receipt, to move under the paid order's number.
    other_order, other_receipt = read(app, org, "D04/po"), read(app, org, "D04/grn-1")
    as_saved(owner_engine, invoice, users[Role.MANAGER], decision, fits=True)
    number = result(manager, invoice)["run"]["order"]["number"]
    for document, changed in (
        (invoice, change("grand_total", "1.00")),
        (order, change("qty", "1", row=1)),
        (order, change("document_number", "NIS-PO-9999")),  # the old number is the paid one
        (receipt, change("accepted_qty", "1", row=1)),
        (receipt, change("po_reference", "NIS-PO-9999")),
        (other_order, change("document_number", number)),  # and here the new one is
        (other_receipt, change("po_reference", number)),
    ):
        refused = send(manager, document, changed)
        assert (refused.status_code, error_code(refused)) == (409, "already_decided"), changed
    assert count(owner_engine, "field_corrections") == 0
    saved(app, manager, other_order, change("qty", "121", row=1))  # nobody has paid for this one


# ---- What the database itself refuses ----


@pytest.fixture
def matched(app: FastAPI, org: UUID, manager: TestClient) -> str:
    invoice = read(app, org, "D01/po", "D01/grn-1", "D01/invoice")
    confirmed(app, manager, invoice)
    return invoice


@pytest.mark.parametrize("decision", PAID)
def test_the_database_saves_one_final_decision_only(
    matched: str, owner_engine: Engine, users: dict[Role, UUID], decision: str
) -> None:
    as_saved(owner_engine, matched, users[Role.CLERK], "cleared")
    with pytest.raises(IntegrityError):
        as_saved(owner_engine, matched, users[Role.CLERK], decision)
    with pytest.raises(IntegrityError):
        as_saved(owner_engine, matched, users[Role.MANAGER], "reject")


@pytest.mark.parametrize(
    ("decision", "changes"),
    [
        ("cleared", {"approved_amount": Decimal("1.00")}),  # another amount needs an adjustment
        ("cleared", {"approved_amount": None}),
        ("cleared", {"invoice_total": None}),
        ("cleared", {"reason_code": "other"}),
        ("approve_as_invoiced", {}),  # it matches, so there is nothing to override
        ("approve_with_adjustment", {}),
        ("hold", {"approved_amount": Decimal("1.00")}),
        ("hold", {"reason": None}),
        ("reject", {"reason": "  "}),
        ("paid", {}),
        ("hold", {"outcome": "HOLD"}),  # not the outcome of that result
    ],
)
def test_the_database_refuses_a_wrong_decision_about_a_matched_invoice(
    matched: str, owner_engine: Engine, users: dict[Role, UUID], decision: str,
    changes: dict[str, Any],
) -> None:  # fmt: skip
    with pytest.raises(IntegrityError):
        as_saved(owner_engine, matched, users[Role.MANAGER], decision, **changes)


@pytest.mark.parametrize(
    ("decision", "changes", "is_right"),
    [
        ("approve_as_invoiced", {}, True),
        ("approve_with_adjustment", {"approved_amount": Decimal("0.01")}, True),
        ("approve_with_adjustment", {"reason": None}, True),  # its basis is the reason
        ("cleared", {}, False),
        ("approve_as_invoiced", {"reason": ""}, False),
        ("approve_with_adjustment", {"approved_amount": Decimal("0")}, False),
        ("approve_with_adjustment", {"approved_amount": Decimal("99999999.00")}, False),
        ("approve_with_adjustment", {"approved_amount": Decimal("1.001")}, False),
        ("approve_with_adjustment", {"approved_amount": None}, False),
        ("approve_with_adjustment", {"reason_code": None}, False),
        ("approve_with_adjustment", {"reason_code": "because"}, False),
        ("approve_with_adjustment", {"basis": " "}, False),
    ],
)
def test_the_database_checks_a_decision_about_a_mismatch(
    app: FastAPI, org: UUID, owner_engine: Engine, users: dict[Role, UUID], decision: str,
    changes: dict[str, Any], is_right: bool,
) -> None:  # fmt: skip
    invoice = read(app, org, "D04/po", "D04/grn-1", "D04/invoice")
    if is_right:
        as_saved(owner_engine, invoice, users[Role.MANAGER], decision, **changes)
        assert count(owner_engine, "approvals") == 1
    else:
        with pytest.raises(IntegrityError):
            as_saved(owner_engine, invoice, users[Role.MANAGER], decision, **changes)


@pytest.mark.parametrize("decision", ["approve_as_invoiced", "approve_with_adjustment"])
def test_the_database_never_approves_what_is_on_hold(
    app: FastAPI, org: UUID, owner_engine: Engine, users: dict[Role, UUID], decision: str
) -> None:
    invoice = read(app, org, "D04/invoice")  # no order
    with pytest.raises(IntegrityError):
        as_saved(owner_engine, invoice, users[Role.MANAGER], decision)


def test_an_unknown_run_is_refused(
    matched: str, owner_engine: Engine, users: dict[Role, UUID]
) -> None:
    with pytest.raises(IntegrityError):
        as_saved(owner_engine, matched, users[Role.MANAGER], "hold", run_id=uuid4())
