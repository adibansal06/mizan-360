"""Who may clear or approve an invoice, and with what (policy, section 6)."""

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from generators.gstin import check_digit
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from mizan.extraction.fields import SPECS
from mizan.models import Approval, AuditEvent
from mizan.policy import Role
from tests.conftest import as_app, csrf, log_in
from tests.gold import perfect_answer
from tests.reading import add_read, check_all
from tests.test_corrections import add, change, doubtful, saved, send
from tests.test_decisions import decide, manager, org, read, result  # noqa: F401 - fixtures
from tests.test_documents import (  # noqa: F401 - fixtures
    URL,
    clerk,
    count,
    error_code,
    stranger,
)
from tests.test_isolation import add_user
from tests.test_vendors import confirmed

pytestmark = pytest.mark.usefixtures("users")
# ruff: noqa: F811 - fixtures of other modules

D01 = ("D01/po", "D01/grn-1", "D01/invoice")
D04 = ("D04/po", "D04/grn-1", "D04/invoice")  # 120 invoiced, 100 accepted
APPROVALS = ["approve_as_invoiced", "approve_with_adjustment"]
EVERY = ["cleared", *APPROVALS, "hold", "reject"]


def browser(app: FastAPI, owner: Engine, org: UUID, name: str, role: Role) -> TestClient:
    add_user(owner, org, name, role)
    opened = TestClient(app)
    log_in(opened, name)
    return opened


@pytest.fixture
def second(app: FastAPI, owner_engine: Engine, org: UUID) -> TestClient:
    """Another Finance Manager. Confirms the vendors here, so that the others may decide."""
    return browser(app, owner_engine, org, "manager2", Role.MANAGER)


@pytest.fixture
def clerk2(app: FastAPI, owner_engine: Engine, org: UUID) -> TestClient:
    return browser(app, owner_engine, org, "clerk2", Role.CLERK)


@pytest.fixture
def matched(app: FastAPI, org: UUID, second: TestClient) -> str:
    invoice = read(app, org, *D01)
    confirmed(app, second, invoice)
    return invoice


@pytest.fixture
def mismatch(app: FastAPI, org: UUID, second: TestClient) -> str:
    invoice = read(app, org, *D04)
    confirmed(app, second, invoice)
    return invoice


def pay(client: TestClient, invoice: str, decision: str, **changes: Any) -> Any:
    """With everything that the decision needs."""
    body: dict[str, Any] = {"decision": decision, "reason": None if decision == "cleared" else "x"}
    if decision == "approve_with_adjustment":
        body |= {"approved_amount": "100.50", "reason_code": "qty_short_received", "basis": "CN 3"}
    return decide(client, invoice, **{**body, **changes})


def refused(response: Any) -> tuple[int, str]:
    return response.status_code, error_code(response)


def options(client: TestClient, invoice: str) -> dict[str, str | None]:
    return {
        each["decision"]: each["refusal"] and each["refusal"]["code"]
        for each in result(client, invoice)["options"]
    }


# ---- The table: who may do what ----


@pytest.mark.parametrize(
    ("documents", "outcome"),
    [(D01, "MATCHED"), (("D17/po", "D17/grn-1", "D17/invoice"), "MATCHED_WITHIN_TOLERANCE")],
)
@pytest.mark.parametrize("role", ["clerk", "manager"])
def test_a_clerk_and_a_manager_clear_what_matches(
    app: FastAPI, org: UUID, clerk: TestClient, manager: TestClient, second: TestClient,
    owner_engine: Engine, documents: tuple[str, ...], outcome: str, role: str,
) -> None:  # fmt: skip
    invoice = read(app, org, *documents)
    confirmed(app, second, invoice)
    client = clerk if role == "clerk" else manager
    assert options(client, invoice)["cleared"] is None
    done = pay(client, invoice, "cleared")
    assert done.status_code == 201, done.text
    found = result(client, invoice)
    assert found["run"]["outcome"] == outcome
    assert (found["case"]["status"], found["decisions"]) == ("decided", [done.json()])
    assert done.json()["decided_by"] == role.title()
    assert found["options"] == []  # nothing can follow
    total = next(
        f["value"] for f in client.get(f"{URL}/{invoice}").json()["fields"]
        if f["name"] == "grand_total"
    )  # fmt: skip
    assert Decimal(done.json()["approved_amount"]) == Decimal(total)
    assert isinstance(done.json()["approved_amount"], str)
    with Session(owner_engine) as db:
        event = db.scalars(select(AuditEvent).where(AuditEvent.action == "invoice.cleared")).one()
        assert event.after and event.after["approved_amount"] == done.json()["approved_amount"]


@pytest.mark.parametrize("decision", APPROVALS)
def test_a_manager_approves_what_does_not_match(
    mismatch: str, manager: TestClient, decision: str
) -> None:
    done = pay(manager, mismatch, decision)
    assert done.status_code == 201, done.text
    saved_ = done.json()
    if decision == "approve_as_invoiced":
        assert (saved_["approved_amount"], saved_["reason"]) == (saved_["invoice_total"], "x")
    else:
        assert (saved_["approved_amount"], saved_["reason_code"], saved_["basis"]) == (
            "100.50", "qty_short_received", "CN 3",
        )  # fmt: skip
    assert refused(pay(manager, mismatch, "reject")) == (409, "already_decided")


@pytest.mark.parametrize("decision", ["hold", "reject"])
@pytest.mark.parametrize("which", ["matched", "mismatch"])
def test_a_manager_holds_or_rejects_anything(
    request: pytest.FixtureRequest, manager: TestClient, which: str, decision: str
) -> None:
    assert pay(manager, request.getfixturevalue(which), decision).status_code == 201


@pytest.mark.parametrize("decision", [*APPROVALS, "hold", "reject"])
def test_a_clerk_does_nothing_else(mismatch: str, clerk: TestClient, decision: str) -> None:
    done = pay(clerk, mismatch, decision)
    assert refused(done) == (403, "forbidden")
    assert "Only a Finance Manager" in done.json()["error"]["message"]


def test_an_admin_and_a_client_app_do_nothing(
    app: FastAPI, org: UUID, matched: str, use_key: Any, owner_engine: Engine
) -> None:
    admin = TestClient(app)
    log_in(admin, "admin")
    use_key(org)
    program = TestClient(app)
    run = result(admin, matched)["run"]["id"]
    for decision in EVERY:
        assert refused(pay(admin, matched, decision)) == (403, "forbidden")
        done = pay(program, matched, decision, run_id=run, headers=as_app())
        assert refused(done) == (403, "human_required")
    assert set(options(admin, matched).values()) == {"forbidden"}
    shown = program.get(f"{URL}/{matched}/result", headers=as_app()).json()
    assert shown["options"] == []
    assert count(owner_engine, "approvals") == 0


def test_another_client_can_clear_nothing(
    matched: str, stranger: TestClient, clerk: TestClient
) -> None:
    run = result(clerk, matched)["run"]["id"]
    assert pay(stranger, matched, "cleared", run_id=run).status_code == 404


# ---- What must be solved first ----


def test_only_a_match_is_cleared_and_only_the_rest_is_approved(
    mismatch: str, matched: str, manager: TestClient, clerk: TestClient
) -> None:
    assert refused(pay(clerk, mismatch, "cleared")) == (409, "not_matched")
    for decision in APPROVALS:
        assert refused(pay(manager, matched, decision)) == (409, "already_matches")


@pytest.mark.parametrize("decision", APPROVALS)
def test_a_duplicate_or_a_missing_order_is_never_approved(
    app: FastAPI, org: UUID, manager: TestClient, second: TestClient, decision: str
) -> None:
    no_order = read(app, org, "D04/invoice")
    confirmed(app, second, no_order)
    done = pay(manager, no_order, decision)
    assert refused(done) == (409, "must_be_solved")
    assert "order" in done.json()["error"]["message"]
    copy = read(app, org, "D18/po", "D18/grn-1", "D18/invoice-1", "D18/invoice-2")
    done = pay(manager, copy, decision)
    assert refused(done) == (409, "must_be_solved")
    assert "duplicate" in done.json()["error"]["message"]


@pytest.mark.parametrize("decision", APPROVALS)
def test_an_unconfirmed_vendor_is_never_approved(
    app: FastAPI, org: UUID, manager: TestClient, decision: str
) -> None:
    invoice = read(app, org, *D01)
    assert refused(pay(manager, invoice, decision)) == (409, "vendor_unconfirmed")


def test_a_copy_with_an_uncertain_number_is_never_paid(
    app: FastAPI, org: UUID, manager: TestClient, second: TestClient, clerk: TestClient,
    owner_engine: Engine,
) -> None:  # fmt: skip
    """Found by the review: 12,649.60 could be approved a second time."""
    confirmed(app, second, read(app, org, "D18/po", "D18/grn-1"))
    first = read(app, org, "D18/invoice-1")
    assert pay(clerk, first, "cleared").status_code == 201
    copy = add(app, org, "D18/invoice-2", doubtful("D18/invoice-2", "document_number"))
    assert result(manager, copy)["run"]["outcome"] != "HOLD"
    for decision in APPROVALS:
        assert refused(pay(manager, copy, decision)) == (409, "must_be_checked")
    saved(app, clerk, copy, change("document_number"))
    assert result(manager, copy)["run"]["outcome"] == "HOLD"
    for decision in APPROVALS:
        assert refused(pay(manager, copy, decision)) == (409, "must_be_solved")
    assert count(owner_engine, "approvals") == 1


@pytest.mark.parametrize("decision", APPROVALS)
def test_a_copy_of_an_invoice_with_an_uncertain_number_is_never_approved(
    app: FastAPI, org: UUID, manager: TestClient, second: TestClient, decision: str
) -> None:
    """The copy itself is certain, so it isn't on HOLD: DUPLICATE_HARD alone must stop it."""
    confirmed(app, second, read(app, org, "D18/po", "D18/grn-1"))
    add(app, org, "D18/invoice-1", doubtful("D18/invoice-1", "document_number"))
    copy = read(app, org, "D18/invoice-2")
    run = result(manager, copy)["run"]
    assert run["outcome"] != "HOLD"
    assert "DUPLICATE_HARD" in [reason["rule"] for reason in run["reasons"]]
    done = pay(manager, copy, decision)
    assert refused(done) == (409, "must_be_solved")
    assert "duplicate" in done.json()["error"]["message"]


@pytest.mark.parametrize("name", [*sorted(SPECS["invoice"].critical_header), "igst"])
def test_nothing_is_approved_while_a_critical_field_is_uncertain(
    app: FastAPI, org: UUID, manager: TestClient, second: TestClient, clerk: TestClient, name: str
) -> None:
    # D04 prints no total tax, so there the IGST is critical instead. D05 prints one.
    case = "D05" if name == "tax_total" else "D04"
    confirmed(app, second, read(app, org, f"{case}/po", f"{case}/grn-1"))
    invoice = add(app, org, f"{case}/invoice", doubtful(f"{case}/invoice", name))
    for decision in APPROVALS:
        done = pay(manager, invoice, decision)
        assert refused(done) == (409, "must_be_checked")
        message = done.json()["error"]["message"]
        assert name.replace("_", " ").replace("gstin", "GSTIN") in message
        assert "Someone must check" in message and "another person must then approve" in message
    may = options(manager, invoice)
    assert (may["hold"], may["reject"]) == (None, None)
    saved(app, clerk, invoice, change(name))
    if name != "vendor_gstin":  # that one needs the vendor to be linked again too
        assert pay(manager, invoice, "approve_as_invoiced").status_code == 201


def test_nothing_is_approved_while_the_total_is_missing(
    app: FastAPI, org: UUID, manager: TestClient, second: TestClient
) -> None:
    confirmed(app, second, read(app, org, *D04[:2]))
    answer = perfect_answer(D04[2])
    answer["grand_total"] = {"raw_text": "", "page": 0, "evidence": "",
                             "null_reason": "illegible"}  # fmt: skip
    invoice = add(app, org, D04[2], answer)
    done = pay(manager, invoice, "approve_with_adjustment")
    assert refused(done) == (409, "must_be_checked")
    assert "grand total" in done.json()["error"]["message"]


def test_nothing_is_approved_while_a_line_amount_is_uncertain(
    app: FastAPI, org: UUID, manager: TestClient, second: TestClient
) -> None:
    confirmed(app, second, read(app, org, *D04[:2]))
    answer = perfect_answer(D04[2])
    answer["lines"][0]["amount"] = "777.77"  # not on the page
    invoice = add(app, org, D04[2], answer)
    done = pay(manager, invoice, "approve_as_invoiced")
    assert refused(done) == (409, "must_be_checked")
    assert "amount on line 1" in done.json()["error"]["message"]
    assert pay(manager, invoice, "reject").status_code == 201


@pytest.mark.parametrize("decision", APPROVALS)
def test_an_invoice_without_a_line_is_never_approved(
    app: FastAPI, org: UUID, manager: TestClient, second: TestClient, owner_engine: Engine,
    decision: str,
) -> None:  # fmt: skip
    """Its quantities would never count on the order, so the same goods could be paid again."""
    confirmed(app, second, read(app, org, *D04[:2]))
    answer = perfect_answer(D04[2])
    answer["lines"] = []
    invoice = add(app, org, D04[2], answer)
    assert "no_lines" in [r["code"] for r in result(manager, invoice)["run"]["reasons"]]
    done = pay(manager, invoice, decision)
    assert refused(done) == (409, "must_be_checked")
    message = done.json()["error"]["message"]
    assert "No line was read" in message and "upload a better copy" in message
    assert count(owner_engine, "approvals") == 0
    may = options(manager, invoice)
    assert (may["hold"], may["reject"]) == (None, None)
    assert pay(manager, invoice, "hold").status_code == 201
    assert pay(manager, invoice, "reject").status_code == 201


def test_uncertain_values_on_the_order_can_still_be_approved(
    app: FastAPI, org: UUID, manager: TestClient, second: TestClient
) -> None:
    """The Finance Manager sees them on the result, and gives a reason."""
    add_read(app.state.engine, D04[0], org, doubtful(D04[0], "grand_total"))
    invoice = read(app, org, *D04[1:])
    confirmed(app, second, invoice)
    assert "TRUST_GATE" in [r["rule"] for r in result(manager, invoice)["run"]["reasons"]]
    assert pay(manager, invoice, "approve_as_invoiced").status_code == 201


# ---- Separation of duties ----


@pytest.mark.parametrize("which", [0, 1, 2], ids=["order", "receipt", "invoice"])
def test_whoever_settled_a_critical_field_does_not_approve(
    app: FastAPI, org: UUID, manager: TestClient, second: TestClient, which: int
) -> None:
    documents = [read(app, org, name) for name in D04]
    invoice = documents[2]
    confirmed(app, second, invoice)
    saved(app, manager, documents[which], change("document_number"))  # only confirmed
    for decision in APPROVALS:
        done = pay(manager, invoice, decision)
        assert refused(done) == (403, "corrected_by_you")
        message = done.json()["error"]["message"]
        assert ["order", "receipt", "invoice"][which] in message
        assert "Another Finance Manager can" in message
    assert options(manager, invoice)["reject"] is None  # that pays nothing
    assert pay(second, invoice, "approve_as_invoiced").status_code == 403  # their new vendor
    third_party = options(second, invoice)
    assert third_party["approve_as_invoiced"] == "vendor_confirmed_by_you"


def test_whoever_confirmed_a_critical_field_does_not_clear_but_a_colleague_does(
    app: FastAPI, matched: str, clerk: TestClient, clerk2: TestClient
) -> None:
    saved(app, clerk, matched, change("grand_total"))
    done = pay(clerk, matched, "cleared")
    assert refused(done) == (403, "corrected_by_you")
    assert "Another AP Executive or a Finance Manager can" in done.json()["error"]["message"]
    assert pay(clerk2, matched, "cleared").status_code == 201


def test_a_match_after_a_change_needs_a_finance_manager(
    app: FastAPI, org: UUID, clerk: TestClient, clerk2: TestClient, manager: TestClient,
    second: TestClient,
) -> None:  # fmt: skip
    order = read(app, org, "D01/po")
    invoice = read(app, org, "D01/grn-1", "D01/invoice")
    confirmed(app, second, invoice)
    saved(app, clerk, order, change("qty", "9999", row=1))
    assert result(clerk2, invoice)["run"]["outcome"] == "MATCHED"
    done = pay(clerk2, invoice, "cleared")
    assert refused(done) == (403, "changed_by_a_person")
    message = done.json()["error"]["message"]
    assert "Clerk" in message and "Finance Manager" in message
    assert refused(pay(clerk, invoice, "cleared")) == (403, "corrected_by_you")
    assert pay(manager, invoice, "cleared").status_code == 201


def test_the_manager_who_made_the_change_does_not_clear_it(
    app: FastAPI, org: UUID, clerk: TestClient, manager: TestClient, second: TestClient
) -> None:
    """The buyer's GSTIN isn't a critical field, but it decides about BUYER."""
    order = read(app, org, "D01/po")
    invoice = read(app, org, "D01/grn-1", "D01/invoice")
    confirmed(app, second, invoice)
    fields = manager.get(f"{URL}/{order}").json()["fields"]
    gstin = next(f["value"] for f in fields if f["name"] == "buyer_gstin")
    first = "27" + gstin[2:14]
    saved(app, manager, order, change("buyer_gstin", first + check_digit(first)))
    assert result(manager, invoice)["run"]["outcome"] == "MATCHED"
    assert refused(pay(manager, invoice, "cleared")) == (403, "corrected_by_you")
    assert refused(pay(clerk, invoice, "cleared")) == (403, "changed_by_a_person")


def test_a_corrected_gst_rate_needs_a_finance_manager_too(
    app: FastAPI, org: UUID, clerk: TestClient, clerk2: TestClient, second: TestClient
) -> None:
    """Or a clerk could make a wrong rate match by changing the order's."""
    order = read(app, org, "D01/po")
    invoice = read(app, org, "D01/grn-1", "D01/invoice")
    confirmed(app, second, invoice)
    cells = clerk.get(f"{URL}/{order}").json()["lines"][0]["cells"]
    saved(app, clerk, order, change("tax_rate", "5", row=1))
    assert result(clerk, invoice)["run"]["outcome"] == "NEEDS_REVIEW"
    assert "tax_rate" in {each["name"] for each in result(clerk, invoice)["by_people"]}
    saved(app, clerk, order, change("tax_rate", cells["tax_rate"]["value"], row=1))
    assert options(clerk2, invoice)["cleared"] is None  # put back, so nothing is changed


def test_the_first_invoice_of_a_new_vendor(
    app: FastAPI, org: UUID, clerk: TestClient, manager: TestClient
) -> None:
    first = read(app, org, "D18/po", "D18/grn-1", "D18/invoice-1")
    confirmed(app, manager, first)
    assert result(manager, first)["run"]["outcome"] == "MATCHED"
    done = pay(manager, first, "cleared")
    assert refused(done) == (403, "vendor_confirmed_by_you")
    assert "An AP Executive or another Finance Manager can" in done.json()["error"]["message"]
    assert pay(clerk, first, "cleared").status_code == 201
    check_all(app.state.engine)
    second_one = read(app, org, *D04)  # of the same vendor
    assert pay(manager, second_one, "approve_as_invoiced").status_code == 201


def test_a_clerk_does_not_lift_a_managers_hold(
    matched: str, clerk: TestClient, manager: TestClient
) -> None:
    assert pay(manager, matched, "hold").status_code == 201
    assert refused(pay(clerk, matched, "cleared")) == (403, "on_hold")
    assert options(manager, matched)["hold"] == "already_on_hold"
    assert pay(manager, matched, "cleared").status_code == 201


def test_the_screen_is_told_what_the_server_does(
    app: FastAPI, matched: str, mismatch: str, clerk: TestClient, manager: TestClient,
    second: TestClient,
) -> None:  # fmt: skip
    """Every refusal in `options` is the one that the decision gets."""
    saved(app, manager, mismatch, change("grand_total"))
    seen = 0
    for client in (clerk, manager, second):
        for invoice in (matched, mismatch):
            for each in result(client, invoice)["options"]:
                if each["refusal"]:
                    done = pay(client, invoice, each["decision"])
                    assert done.json()["error"]["code"] == each["refusal"]["code"]
                    assert done.json()["error"]["message"] == each["refusal"]["why"]
                    seen += 1
    assert seen > 10


# ---- At the same moment ----


@pytest.mark.parametrize("which", ["matched", "mismatch"])
def test_two_people_at_the_same_moment(
    request: pytest.FixtureRequest, app: FastAPI, org: UUID, manager: TestClient,
    clerk: TestClient, owner_engine: Engine, which: str,
) -> None:  # fmt: skip
    invoice = request.getfixturevalue(which)
    other = clerk
    if which == "mismatch":
        other = browser(app, owner_engine, org, "manager3", Role.MANAGER)
    decision = "cleared" if which == "matched" else "approve_as_invoiced"
    run = result(manager, invoice)["run"]["id"]
    with ThreadPoolExecutor(2) as pool:
        done = [
            pool.submit(pay, client, invoice, decision, run_id=run, headers=csrf(client))
            for client in (manager, other)
        ]
        found = [future.result(timeout=30) for future in done]
    assert sorted(each.status_code for each in found) == [201, 409]
    assert count(owner_engine, "approvals") == 1


# ---- What is sent ----


@pytest.mark.parametrize(
    ("decision", "changes", "field", "problem"),
    [
        ("approve_as_invoiced", {"reason": None}, "reason", "required"),
        ("approve_as_invoiced", {"reason": "  "}, "reason", "required"),
        ("approve_as_invoiced", {"approved_amount": "1"}, "approved_amount", "not_expected"),
        ("approve_with_adjustment", {"approved_amount": None}, "approved_amount", "required"),
        ("approve_with_adjustment", {"approved_amount": "0.00"}, "approved_amount", "not_positive"),
        ("approve_with_adjustment", {"approved_amount": "99999999"}, "approved_amount", "too_much"),
        ("approve_with_adjustment", {"reason_code": None}, "reason_code", "required"),
        ("approve_with_adjustment", {"basis": " "}, "basis", "required"),
    ],
)
def test_what_is_missing_is_named(
    mismatch: str, manager: TestClient, owner_engine: Engine, decision: str,
    changes: dict[str, Any], field: str, problem: str,
) -> None:  # fmt: skip
    done = pay(manager, mismatch, decision, **changes)
    assert refused(done) == (422, "invalid_decision")
    assert done.json()["error"]["details"] == [{"field": field, "problem": problem}]
    assert count(owner_engine, "approvals") == 0


@pytest.mark.parametrize("amount", [100.5, "1.001", "-1", "1e3", "1,000", "NaN", ""])
def test_an_amount_is_text_with_at_most_two_decimals(
    mismatch: str, manager: TestClient, amount: object
) -> None:
    done = pay(manager, mismatch, "approve_with_adjustment", approved_amount=amount)
    assert done.status_code == 422


def test_the_whole_total_is_the_most(mismatch: str, manager: TestClient) -> None:
    fields = manager.get(f"{URL}/{mismatch}").json()["fields"]
    total = next(f["value"] for f in fields if f["name"] == "grand_total")
    done = pay(manager, mismatch, "approve_with_adjustment", approved_amount=total)
    assert done.status_code == 201


def test_the_proposed_difference_is_shown_and_never_used(
    mismatch: str, matched: str, manager: TestClient, owner_engine: Engine
) -> None:
    """D04: 20 too many at 245.00."""
    assert Decimal(result(manager, mismatch)["proposed_difference"]) == 4900
    assert result(manager, matched)["proposed_difference"] is None
    assert pay(manager, mismatch, "approve_with_adjustment").status_code == 201
    with Session(owner_engine) as db:
        assert db.scalars(select(Approval.approved_amount)).all() == [Decimal("100.50")]


# ---- The document list, and corrections after it ----


def test_the_list_shows_the_last_decision(
    matched: str, mismatch: str, manager: TestClient, clerk: TestClient
) -> None:
    def listed() -> dict[str, str | None]:
        return {each["id"]: each["decision"] for each in clerk.get(URL).json()["items"]}

    assert set(listed().values()) == {None}
    pay(clerk, matched, "cleared")
    pay(manager, mismatch, "hold")
    assert (listed()[matched], listed()[mismatch]) == ("cleared", "hold")
    pay(manager, mismatch, "approve_as_invoiced")
    assert listed()[mismatch] == "approve_as_invoiced"


def test_a_cleared_invoice_cannot_be_corrected(matched: str, clerk: TestClient) -> None:
    assert pay(clerk, matched, "cleared").status_code == 201
    assert refused(send(clerk, matched, change("grand_total"))) == (409, "already_decided")
