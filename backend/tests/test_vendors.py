"""Linking documents to vendors, and a person confirming one (policy, sections 3 and 6).

Made-up perfect answers, so this says nothing about how well an AI reads.
"""

import json
from concurrent.futures import ThreadPoolExecutor
from itertools import combinations
from typing import Any
from uuid import UUID, uuid4

import pytest
from alembic import command
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, select, text
from sqlalchemy.exc import IntegrityError, ProgrammingError
from sqlalchemy.orm import Session

from mizan import vendors, worker
from mizan.ai import Ai
from mizan.db import scope_to_org
from mizan.extraction import parse
from mizan.migrations.config import alembic_config
from mizan.models import AuditEvent, Document, Vendor, VendorAlias, VendorIdentifier
from mizan.reconciliation import runs
from mizan.reconciliation.engine import ReconInput, RuleConfig, reconcile
from mizan.vendors import SIMILAR_NAMES_FROM, name_key
from tests.conftest import as_app, csrf, log_in
from tests.extra_cases import NEW_REGISTRATION, OTHER_COMPANY
from tests.gold import DEV_FILES, perfect_answer
from tests.reading import add_read, check_all
from tests.test_decisions import decide, manager, org, read, result  # noqa: F401 - fixtures
from tests.test_documents import (  # noqa: F401 - fixtures
    URL,
    clerk,
    count,
    error_code,
    stranger,
)
from tests.test_runs import add_policy

pytestmark = pytest.mark.usefixtures("users")
# ruff: noqa: F811 - fixtures of other modules

V01, V05, V09 = "03ZQACK0000A1ZC", "06ZQECC0000E1Z2", "06ZQJCD0000J1ZL"


def vendor_of(client: TestClient, document: str) -> Any:
    response = client.get(f"{URL}/{document}/vendor")
    assert response.status_code == 200, response.text
    return response.json()


def confirm(client: TestClient, document: str, **changes: Any) -> Any:
    accepted = changes.pop("accepted", None) or vendor_of(client, document)["to_confirm"]
    headers = changes.pop("headers", None) or csrf(client)
    body = {"accepted": accepted, **changes}
    return client.post(f"{URL}/{document}/vendor/confirm", json=body, headers=headers)


def link(client: TestClient, document: str, vendor_id: str, **changes: Any) -> Any:
    headers = changes.pop("headers", None) or csrf(client)
    body = {"vendor_id": vendor_id, "current_vendor_id": None, **changes}
    return client.post(f"{URL}/{document}/vendor/link", json=body, headers=headers)


def confirmed(app: FastAPI, client: TestClient, document: str) -> str:
    """Confirms the document's vendor and gives its id."""
    done = confirm(client, document)
    assert done.status_code == 200, done.text
    check_all(app.state.engine)
    vendor_id: str = done.json()["vendor"]["id"]
    return vendor_id


def codes(client: TestClient, invoice: str) -> list[str]:
    return [r["code"] or r["rule"] for r in result(client, invoice)["run"]["reasons"]]


def outcome(client: TestClient, invoice: str) -> str:
    found: str = result(client, invoice)["run"]["outcome"]
    return found


# ---- 1. No match while checks are missing ----


def test_after_confirming_a_perfect_invoice_still_waits_for_the_missing_checks(
    app: FastAPI, org: UUID, manager: TestClient
) -> None:
    invoice = read(app, org, "D01/po", "D01/grn-1", "D01/invoice")
    assert set(codes(manager, invoice)) == {"checks_not_built", "vendor_unconfirmed"}
    confirmed(app, manager, invoice)
    assert outcome(manager, invoice) == "NEEDS_REVIEW"
    [reason] = result(manager, invoice)["run"]["reasons"]
    assert reason["code"] == "checks_not_built"
    assert "the same invoice sent twice" in reason["sentence"]


# ---- 2. How a document finds its vendor ----


def test_the_same_gstin_links_every_kind_of_document(
    app: FastAPI, org: UUID, manager: TestClient, owner_engine: Engine
) -> None:
    documents = [read(app, org, f"D01/{name}") for name in ("po", "grn-1", "invoice")]
    first = vendor_of(manager, documents[0])
    assert (first["status"], first["linked_via"]) == ("not_confirmed", "gstin")
    assert (first["vendor"]["gstins"], first["vendor"]["pan"]) == ([V01], V01[2:12])
    assert len({vendor_of(manager, d)["vendor"]["id"] for d in documents}) == 1
    vendor_id = confirmed(app, manager, documents[-1])
    later = vendor_of(manager, read(app, org, "D13/invoice-1"))
    assert (later["status"], later["linked_via"], later["linked_by"]) == (
        "confirmed", "gstin", None,
    )  # fmt: skip
    assert later["vendor"]["id"] == vendor_id
    assert count(owner_engine, "vendors") == 1


def test_ext_11_the_same_name_with_another_gstin_never_links(
    app: FastAPI, org: UUID, manager: TestClient
) -> None:
    known = confirmed(app, manager, read(app, org, "D01/invoice"))
    found = vendor_of(manager, read(app, org, "X03/invoice"))
    assert found["printed_name"] == "Kalpanik Fasteners Pvt. Ltd."
    assert found["status"] == "not_confirmed"
    assert found["vendor"]["id"] != known
    assert (found["vendor"]["gstins"], found["suggestions"]) == ([OTHER_COMPANY], [])
    same = vendor_of(manager, read(app, org, "D11/po"))["vendor"]["id"]
    assert vendor_of(manager, read(app, org, "D11/invoice"))["vendor"]["id"] == same


def test_rel_03_a_new_vendor_is_unverified(app: FastAPI, org: UUID, manager: TestClient) -> None:
    invoice = read(app, org, "D01/po", "D01/grn-1", "D01/invoice")
    found = vendor_of(manager, invoice)
    assert (found["vendor"]["status"], found["vendor"]["confirmed_by"]) == ("unverified", None)
    assert found["to_confirm"] == {
        "vendor_id": found["vendor"]["id"], "name": "Kalpanik Fasteners Pvt. Ltd.",
        "gstins": [V01], "gstins_on_no_document": [], "pan": V01[2:12],
    }  # fmt: skip
    assert (outcome(manager, invoice), found["can_link"]) == ("NEEDS_REVIEW", False)


def test_rel_04_a_new_gstin_of_a_known_company_is_only_suggested(
    app: FastAPI, org: UUID, manager: TestClient, owner_engine: Engine
) -> None:
    known = confirmed(app, manager, read(app, org, "D01/invoice"))
    invoice = read(app, org, "X01/po", "X01/grn-1", "X01/invoice")
    found = vendor_of(manager, invoice)
    assert (found["status"], found["vendor"], found["can_link"]) == ("suggested", None, True)
    [suggestion] = found["suggestions"]
    assert (suggestion["vendor"]["id"], suggestion["because"]) == (known, "same_pan")
    assert "vendor_unconfirmed" in codes(manager, invoice)
    assert count(owner_engine, "vendors") == 1

    done = link(manager, invoice, known, add_gstin=NEW_REGISTRATION)
    assert (done.status_code, done.json()["linked_by"]) == (200, "Manager")
    assert done.json()["vendor"]["gstins"] == sorted([V01, NEW_REGISTRATION])
    check_all(app.state.engine)
    # The order shows the company's other GSTIN, and that isn't a mismatch. But X01 still charges
    # CGST and SGST, as from the company's first state.
    assert codes(manager, invoice) == ["wrong_tax_head", "checks_not_built"]
    again = vendor_of(manager, read(app, org, "X01/invoice"))
    assert (again["status"], again["linked_via"]) == ("confirmed", "gstin")


@pytest.mark.parametrize("case", ["X02", "X04"])
def test_ext_08_and_ext_10_without_a_usable_gstin_nothing_is_created_or_saved(
    app: FastAPI, org: UUID, manager: TestClient, clerk: TestClient, owner_engine: Engine, case: str
) -> None:
    stray = read(app, org, f"{case}/invoice")
    found = vendor_of(manager, stray)
    assert (found["status"], found["usable_gstin"], found["to_confirm"]) == ("none", None, None)
    assert count(owner_engine, "vendors") == 0
    known = confirmed(
        app, manager, read(app, org, "D05/invoice" if case == "X02" else "D01/invoice")
    )
    before = count(owner_engine, "vendor_identifiers"), count(owner_engine, "vendor_aliases")

    found = vendor_of(manager, stray)
    [suggestion] = found["suggestions"]
    assert (found["status"], suggestion["because"]) == ("suggested", "similar_name")
    done = link(clerk, stray, known)
    assert (done.status_code, done.json()["status"]) == (200, "confirmed")
    check_all(app.state.engine)
    after = count(owner_engine, "vendor_identifiers"), count(owner_engine, "vendor_aliases")
    assert before == after
    reasons = codes(manager, stray)
    assert "TRUST_GATE" in reasons  # still asks for the GSTIN
    assert "vendor_unconfirmed" not in reasons


@pytest.mark.parametrize("name", ["evidence", "buyer"])
def test_a_gstin_that_is_not_surely_the_suppliers_creates_no_vendor(
    app: FastAPI, org: UUID, owner_engine: Engine, name: str
) -> None:
    answer = perfect_answer("D01/invoice")
    if name == "evidence":
        answer["vendor_gstin"] |= {"evidence": "not on the page"}
    else:  # the AI took the buyer's for the supplier's
        answer["vendor_gstin"] = answer["buyer_gstin"]
    add_read(app.state.engine, "D01/invoice", org, answer)
    check_all(app.state.engine)
    assert count(owner_engine, "vendors") == 0


def test_a_type_in_question_or_an_unread_document_has_no_vendor(
    app: FastAPI, org: UUID, manager: TestClient, owner_engine: Engine
) -> None:
    answer = {**perfect_answer("D01/invoice"), "detected_type": "purchase_order"}
    document = str(add_read(app.state.engine, "D01/invoice", org, answer))
    check_all(app.state.engine)
    found = vendor_of(manager, document)
    assert (found["status"], found["printed_gstin"], found["can_link"]) == ("none", None, False)
    refused = link(manager, document, str(uuid4()))
    assert (refused.status_code, error_code(refused)) == (409, "not_read_yet")


def test_two_documents_read_at_the_same_moment_create_one_vendor(
    app: FastAPI, org: UUID, owner_engine: Engine
) -> None:
    for name in ("D01/invoice", "D13/invoice-1", "D13/po", "D01/po"):  # two orders
        add_read(app.state.engine, name, org)
    at_once(app, 4)
    check_all(app.state.engine)
    assert count(owner_engine, "vendors") == 1
    assert count(owner_engine, "vendor_identifiers") == 2
    with owner_engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM jobs WHERE attempts <> 1")) == 0


def at_once(app: FastAPI, times: int) -> None:
    engine = app.state.engine
    with ThreadPoolExecutor(times) as pool:
        jobs = [pool.submit(worker.run_once, engine, worker.job_types(Ai())) for _ in range(times)]
        assert all(job.result(timeout=60) for job in jobs)


# ---- Names ----


@pytest.mark.parametrize(
    "name",
    ["Kissa Packaging Pvt. Ltd.", "KISSA PACKAGING PRIVATE LIMITED", "M/s Kissa Packaging (P) Ltd",
     "Kissa  Packaging LLP", "Kissa-Packaging Limited"],
)  # fmt: skip
def test_endings_and_punctuation_do_not_count(name: str) -> None:
    assert name_key(name) == "kissa packaging"


def test_a_name_of_only_endings_is_kept() -> None:
    assert (name_key("Limited"), name_key("A & B Ltd")) == ("limited", "a and b")


def test_on_the_dev_sets_the_limit_never_mixes_up_two_companies(owner_engine: Engine) -> None:
    """D01 to D20 have 12 vendors. The one name variant (D11) is the same after name_key()."""
    names: dict[str, set[str]] = {}
    for file in DEV_FILES:
        answer = perfect_answer(file)
        gstin, name = (answer[f]["raw_text"] for f in ("vendor_gstin", "vendor_name"))
        if gstin:
            names.setdefault(gstin[2:12], set()).add(name_key(name))
    assert len(names) == 12
    assert all(len(keys) == 1 for keys in names.values())
    keys = [next(iter(found)) for found in names.values()]
    with owner_engine.connect() as conn:
        alike = [
            conn.scalar(text("SELECT similarity(:a, :b)"), {"a": a, "b": b})
            for a, b in combinations(keys, 2)
        ]
    assert max(alike) < SIMILAR_NAMES_FROM


# ---- 3. Mismatches ----


def test_rel_01_the_order_of_another_vendor(app: FastAPI, org: UUID, manager: TestClient) -> None:
    order = read(app, org, "D20/po")
    invoice = read(app, org, "D20/grn-1", "D20/invoice")
    assert "vendor_po_mismatch" not in codes(manager, invoice)  # not while it is unconfirmed
    confirmed(app, manager, invoice)
    assert outcome(manager, invoice) == "MISMATCH"
    assert codes(manager, invoice)[0] == "vendor_po_mismatch"
    assert vendor_of(manager, order)["vendor"]["gstins"] == [V09]  # never corrected


def test_rel_13_the_receipt_of_another_vendor(app: FastAPI, org: UUID, manager: TestClient) -> None:
    """D20's receipt with the number of D01's order on it."""
    invoice = read(app, org, "D01/po", "D01/grn-1", "D01/invoice")
    confirmed(app, manager, invoice)
    other = read(app, org, "D20/grn-1")
    with Session(app.state.engine) as db, db.begin():
        scope_to_org(db, org)
        number = perfect_answer("D01/po")["document_number"]["raw_text"]
        db.execute(
            text("UPDATE goods_receipts SET po_reference = :n WHERE document_id = :d"),
            {"n": number, "d": other},
        )
        vendors.check_documents(db, org, {UUID(other)})
    check_all(app.state.engine)
    run = result(manager, invoice)["run"]
    [mismatch] = [r for r in run["reasons"] if r["code"] == "vendor_po_mismatch"]
    assert (run["outcome"], mismatch["rule"]) == ("MISMATCH", "VENDOR_CONSISTENCY")
    assert "GRN-5180" in mismatch["sentence"] and "Order" not in mismatch["sentence"]


def test_an_order_without_a_vendor_is_named_and_can_be_linked(
    app: FastAPI, org: UUID, manager: TestClient, clerk: TestClient
) -> None:
    answer = perfect_answer("D01/po")
    answer["vendor_gstin"] = {"raw_text": "", "page": 0, "evidence": "", "null_reason": "illegible"}
    order = str(add_read(app.state.engine, "D01/po", org, answer))
    invoice = read(app, org, "D01/grn-1", "D01/invoice")
    known = confirmed(app, manager, invoice)
    [unknown] = [
        r for r in result(manager, invoice)["run"]["reasons"] if r["code"] == "vendor_unknown"
    ]
    assert unknown["outcome"] == "NEEDS_REVIEW" and "order NIS-PO-2301" in unknown["sentence"]
    assert link(clerk, order, known).status_code == 200
    check_all(app.state.engine)
    assert "vendor_unknown" not in codes(manager, invoice)


# ---- 4. Another PAN is another company ----


@pytest.mark.parametrize("add", [None, OTHER_COMPANY])
def test_a_stranger_is_never_linked_to_a_trusted_vendor(
    app: FastAPI, org: UUID, manager: TestClient, owner_engine: Engine, add: str | None
) -> None:
    known = confirmed(app, manager, read(app, org, "D01/invoice"))
    stray = read(app, org, "X03/invoice")
    current = vendor_of(manager, stray)["vendor"]["id"]
    refused = link(manager, stray, known, current_vendor_id=current, add_gstin=add)
    assert (refused.status_code, error_code(refused)) == (409, "different_company")
    assert "another company" in refused.json()["error"]["message"]
    assert vendor_of(manager, stray)["vendor"]["id"] == current
    assert confirmed(app, manager, stray) == current  # as a new vendor
    assert count(owner_engine, "vendors") == 2


# ---- 5. Checking again ----


def test_confirming_checks_every_waiting_invoice_again_each_time(
    app: FastAPI, org: UUID, manager: TestClient
) -> None:
    invoices = [
        read(app, org, "D01/po", "D01/grn-1", "D01/invoice"),
        read(app, org, "D13/po", "D13/grn-1", "D13/invoice-1"),
        read(app, org, "D13/invoice-2"),
    ]
    others = read(app, org, "D05/invoice")
    shown = [read(app, org, "X01/po", "X01/grn-1", "X01/invoice") for _ in range(2)]
    known = confirmed(app, manager, invoices[0])
    for invoice in invoices:
        assert "vendor_unconfirmed" not in codes(manager, invoice)
    assert "vendor_unconfirmed" in codes(manager, others)
    assert "vendor_unconfirmed" in codes(manager, shown[0])
    # A second action for the same vendor needs new job keys. Both invoices wait for this GSTIN.
    assert link(manager, shown[0], known, add_gstin=NEW_REGISTRATION).status_code == 200
    for waiting in (invoices[0], shown[1]):  # the first was already checked for this vendor
        assert manager.get(f"{URL}/{waiting}").json()["check_status"] == "waiting"
    check_all(app.state.engine)
    for invoice in shown:
        assert "vendor_unconfirmed" not in codes(manager, invoice)
    assert vendor_of(manager, shown[1])["linked_via"] == "gstin"
    confirmed(app, manager, others)
    assert "vendor_unconfirmed" not in codes(manager, others)


def test_confirming_an_unverified_company_from_its_new_gstin_adds_exactly_what_is_shown(
    app: FastAPI, org: UUID, manager: TestClient, owner_engine: Engine
) -> None:
    first = read(app, org, "D01/invoice")
    second = read(app, org, "X01/invoice")
    found = vendor_of(manager, second)
    assert (found["status"], found["can_link"]) == ("suggested", False)
    accepted = found["to_confirm"]
    assert accepted["gstins"] == sorted([V01, NEW_REGISTRATION])
    for wrong in ({"gstins": [V01]}, {"name": "Another name"}, {"pan": "ZQZZZ0000Z"}):
        refused = confirm(manager, second, accepted={**accepted, **wrong})
        assert (refused.status_code, error_code(refused)) == (409, "vendor_changed")
    assert count(owner_engine, "vendor_identifiers") == 2
    assert confirm(manager, second).json()["vendor"]["gstins"] == accepted["gstins"]
    check_all(app.state.engine)
    assert vendor_of(manager, first)["status"] == "confirmed"
    assert count(owner_engine, "vendor_aliases") == 1  # no other name was added


# ---- 6. Who may ----


def test_only_a_finance_manager_accepts_a_vendor_or_a_gstin(
    app: FastAPI, org: UUID, manager: TestClient, clerk: TestClient, owner_engine: Engine,
    use_key: Any,
) -> None:  # fmt: skip
    invoice = read(app, org, "D01/invoice")
    accepted = vendor_of(clerk, invoice)["to_confirm"]
    assert error_code(confirm(clerk, invoice)) == "forbidden"
    use_key(org)
    program = TestClient(app)
    refused = confirm(program, invoice, accepted=accepted, headers=as_app())
    assert (refused.status_code, error_code(refused)) == (403, "human_required")
    known = confirmed(app, manager, invoice)
    new = read(app, org, "X01/invoice")
    refused = link(clerk, new, known, add_gstin=NEW_REGISTRATION)
    assert (refused.status_code, error_code(refused)) == (403, "forbidden")
    refused = link(clerk, new, known)  # hiding it from the server doesn't help
    assert (refused.status_code, error_code(refused)) == (409, "vendor_changed")
    refused = link(program, new, known, add_gstin=NEW_REGISTRATION, headers=as_app())
    assert (refused.status_code, error_code(refused)) == (403, "human_required")
    assert vendor_of(manager, new)["vendor"] is None
    assert count(owner_engine, "vendor_identifiers") == 2


def test_the_audit_history_holds_only_ids_and_reasons(
    app: FastAPI, org: UUID, manager: TestClient, owner_engine: Engine
) -> None:
    invoice = read(app, org, "D05/invoice")
    done = confirm(manager, invoice, reason="Called them")
    vendor_id = done.json()["vendor"]["id"]
    stray = read(app, org, "X02/invoice")
    link(manager, stray, vendor_id, reason="Same letterhead")
    with Session(owner_engine) as db:
        events = {
            e.action: (e.before, e.after)
            for e in db.scalars(select(AuditEvent).where(AuditEvent.actor_user_id.is_not(None)))
        }
        assert db.scalars(select(Vendor.confirm_reason)).one() == "Called them"
        assert "Same letterhead" in db.scalars(select(Document.vendor_link_reason)).all()
    assert events["vendor.confirmed"][1] == {
        "vendor_id": vendor_id, "gstin_added": False, "reason": "Called them",
    }  # fmt: skip
    assert events["document.vendor_linked"] == (
        {"vendor_id": None},
        {"vendor_id": vendor_id, "gstin_added": False, "reason": "Same letterhead"},
    )  # fmt: skip
    assert "Chitrakatha" not in json.dumps(list(events.values()))


# ---- 7. Other clients ----


def test_another_clients_vendor_is_never_found_suggested_or_changed(
    app: FastAPI, org: UUID, manager: TestClient, stranger: TestClient, owner_engine: Engine
) -> None:
    invoice = read(app, org, "D01/invoice")
    known = confirmed(app, manager, invoice)
    with owner_engine.begin() as conn:
        conn.execute(text("UPDATE users SET role = 'manager' WHERE username = 'stranger'"))
        other = conn.scalars(text("SELECT org_id FROM users WHERE username = 'stranger'")).one()
    add_policy(app.state.engine, other)
    assert stranger.get(f"{URL}/{invoice}/vendor").status_code == 404
    accepted: dict[str, Any] = {
        "vendor_id": known,
        "name": None,
        "gstins": [],
        "gstins_on_no_document": [],
        "pan": "",
    }
    assert confirm(stranger, invoice, accepted=accepted).status_code == 404
    assert stranger.get("/api/v1/vendors").json() == {"items": []}

    theirs = read(app, other, "D01/invoice")  # the same GSTIN
    found = vendor_of(stranger, theirs)
    assert (found["status"], found["suggestions"]) == ("not_confirmed", [])
    assert found["vendor"]["id"] != known
    for name in ("X01/invoice", "X04/invoice"):  # the same PAN; the same name
        stray = read(app, other, name)
        assert known not in json.dumps(vendor_of(stranger, stray))
        assert link(stranger, stray, known).status_code == 404
    assert vendor_of(manager, invoice)["vendor"]["gstins"] == [V01]


def test_the_database_refuses_shared_identifiers_links_across_clients_and_rewriting(
    app: FastAPI, org: UUID, manager: TestClient, stranger: TestClient, owner_engine: Engine
) -> None:
    known = confirmed(app, manager, read(app, org, "D01/invoice"))
    with owner_engine.connect() as conn:
        other = conn.scalars(text("SELECT org_id FROM users WHERE username = 'stranger'")).one()
    rows: list[Any] = [
        VendorIdentifier(vendor_id=known, kind="gstin", value="x"),
        VendorAlias(vendor_id=known, name="x", name_key="x"),
        Document(
            doc_type="invoice", sha256="x", file_name="x", byte_size=1, page_count=1,
            vendor_id=known, vendor_linked_via="gstin", vendor_linked_at=text("now()"),
        ),
    ]  # fmt: skip
    for row in rows:
        with Session(app.state.engine) as db:
            scope_to_org(db, other)
            db.add(row)
            with pytest.raises(IntegrityError, match="violates foreign key"):
                db.flush()
    with Session(app.state.engine) as db:
        scope_to_org(db, org)
        db.add(VendorIdentifier(vendor_id=known, kind="gstin", value=V01))
        with pytest.raises(IntegrityError, match="uq_vendor_identifiers"):
            db.flush()
    for statement in (
        "UPDATE vendor_identifiers SET value = 'x'", "DELETE FROM vendor_identifiers",
        "DELETE FROM vendor_aliases", "DELETE FROM vendors",
    ):  # fmt: skip
        with Session(app.state.engine) as db, pytest.raises(ProgrammingError, match="permission"):
            db.execute(text(statement))


# ---- 8. Two people, and two connections ----


def test_two_people_confirm_at_once(
    app: FastAPI, org: UUID, manager: TestClient, owner_engine: Engine
) -> None:
    invoice = read(app, org, "D01/invoice")
    accepted = vendor_of(manager, invoice)["to_confirm"]
    browsers = [manager, TestClient(app)]
    log_in(browsers[1], "manager")
    with ThreadPoolExecutor(2) as pool:
        done = [pool.submit(confirm, b, invoice, accepted=accepted) for b in browsers]
        answers = [future.result(timeout=30) for future in done]
    assert sorted(a.status_code for a in answers) == [200, 409]
    assert error_code(next(a for a in answers if a.status_code == 409)) == "vendor_changed"
    assert vendor_of(manager, invoice)["status"] == "confirmed"
    with owner_engine.connect() as conn:
        events = text("SELECT count(*) FROM audit_events WHERE action = 'vendor.confirmed'")
        assert conn.scalar(events) == 1


def test_a_job_and_a_person_never_block_each_other(
    app: FastAPI, org: UUID, manager: TestClient, clerk: TestClient
) -> None:
    """Both take the vendor lock before the order lock. This connection holds the first, so
    neither of them may hold the second. If one did, Postgres would report a deadlock here."""
    known = confirmed(app, manager, read(app, org, "D05/invoice"))
    stray = read(app, org, "X02/invoice")
    add_read(app.state.engine, "X02/po", org)  # its job has a document to link
    with ThreadPoolExecutor(2) as pool:
        with Session(app.state.engine) as db, db.begin():
            scope_to_org(db, org)
            vendors.lock(db, org)
            job = pool.submit(worker.run_once, app.state.engine, worker.job_types(Ai()))
            person = pool.submit(link, clerk, stray, known)
            waiting = text(
                "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted"
            )
            for _ in range(100):
                if db.scalar(waiting) == 2:
                    break
                db.execute(text("SELECT pg_sleep(0.1)"))
            assert db.scalar(waiting) == 2
            document = db.get(Document, UUID(stray))
            assert document is not None
            runs.lock_order_of(db, document)
        assert job.result(timeout=30) is True
        assert person.result(timeout=30).status_code == 200


# ---- Changing a choice ----


def test_a_wrong_choice_can_be_changed_until_the_invoice_is_decided(
    app: FastAPI, org: UUID, manager: TestClient, clerk: TestClient, owner_engine: Engine
) -> None:
    wrong = confirmed(app, manager, read(app, org, "D01/invoice"))
    right = confirmed(app, manager, read(app, org, "D05/po"))
    stray = read(app, org, "X02/po", "X02/grn-1", "X02/invoice")
    assert link(clerk, stray, wrong).status_code == 200
    check_all(app.state.engine)
    assert codes(manager, stray)[0] == "vendor_po_mismatch"

    late = link(clerk, stray, right)  # still thinks that nothing is linked
    assert (late.status_code, error_code(late)) == (409, "vendor_changed")
    same = link(clerk, stray, wrong, current_vendor_id=wrong)
    assert (same.status_code, error_code(same)) == (409, "already_linked")
    assert link(clerk, stray, right, current_vendor_id=wrong).status_code == 200
    check_all(app.state.engine)
    assert "vendor_po_mismatch" not in codes(manager, stray)
    with Session(owner_engine) as db:
        last = db.scalars(
            select(AuditEvent)
            .where(AuditEvent.action == "document.vendor_linked", AuditEvent.before.is_not(None))
            .order_by(AuditEvent.created_at.desc())
        ).first()
        assert last and (last.before, last.after) == (
            {"vendor_id": wrong}, {"vendor_id": right, "gstin_added": False, "reason": None},
        )  # fmt: skip

    runs_before = result(manager, stray)["run"]["run_no"]
    assert decide(manager, stray).status_code == 201
    assert vendor_of(manager, stray)["can_link"] is False
    refused = link(manager, stray, wrong, current_vendor_id=right)
    assert (refused.status_code, error_code(refused)) == (409, "already_decided")
    check_all(app.state.engine)
    assert result(manager, stray)["run"]["run_no"] == runs_before


def test_an_orders_choice_is_kept_once_an_invoice_that_uses_it_is_decided(
    app: FastAPI, org: UUID, manager: TestClient
) -> None:
    known = confirmed(app, manager, read(app, org, "D01/invoice"))
    answer = perfect_answer("D05/po")
    answer["vendor_gstin"] = {"raw_text": "", "page": 0, "evidence": "", "null_reason": "illegible"}
    order = str(add_read(app.state.engine, "D05/po", org, answer))
    invoice = read(app, org, "D05/invoice")
    right = confirmed(app, manager, invoice)
    assert decide(manager, invoice).status_code == 201
    # The first choice is still possible, because later invoices need it.
    assert link(manager, order, known).status_code == 200
    refused = link(manager, order, right, current_vendor_id=known)
    assert (refused.status_code, error_code(refused)) == (409, "already_decided")


def test_an_order_without_a_number_has_nothing_to_do_with_invoices_without_an_order(
    app: FastAPI, org: UUID, manager: TestClient
) -> None:
    nothing = {"raw_text": "", "page": 0, "evidence": "", "null_reason": "illegible"}
    wrong = confirmed(app, manager, read(app, org, "D05/invoice"))
    right = confirmed(app, manager, read(app, org, "D20/po"))
    answer = {**perfect_answer("D01/po"), "document_number": nothing, "vendor_gstin": nothing}
    order = str(add_read(app.state.engine, "D01/po", org, answer))
    alone = {**perfect_answer("D13/invoice-1"), "po_reference": nothing}
    invoice = str(add_read(app.state.engine, "D13/invoice-1", org, alone))
    check_all(app.state.engine)
    assert link(manager, order, wrong).status_code == 200
    assert decide(manager, invoice).status_code == 201
    assert link(manager, order, right, current_vendor_id=wrong).status_code == 200


def test_a_rejected_invoice_does_not_change(app: FastAPI, org: UUID, manager: TestClient) -> None:
    first = read(app, org, "D01/invoice")
    second = read(app, org, "D13/invoice-1")
    assert decide(manager, first).status_code == 201
    assert vendor_of(manager, first)["to_confirm"] is None
    accepted = vendor_of(manager, second)["to_confirm"]
    refused = confirm(manager, first, accepted=accepted)
    assert (refused.status_code, error_code(refused)) == (409, "already_decided")
    confirmed(app, manager, second)
    assert result(manager, first)["run"]["run_no"] == 1


def test_a_link_by_gstin_cannot_be_changed_by_hand(
    app: FastAPI, org: UUID, manager: TestClient
) -> None:
    invoice = read(app, org, "D01/invoice")
    known = confirmed(app, manager, invoice)
    refused = link(manager, invoice, known, current_vendor_id=known, add_gstin=V01)
    assert (refused.status_code, error_code(refused)) == (409, "linked_by_gstin")


def test_a_vendor_must_be_confirmed_before_it_can_be_chosen(
    app: FastAPI, org: UUID, manager: TestClient
) -> None:
    new = vendor_of(manager, read(app, org, "D05/invoice"))["vendor"]["id"]
    stray = read(app, org, "X02/invoice")
    refused = link(manager, stray, new)
    assert (refused.status_code, error_code(refused)) == (409, "vendor_not_confirmed")
    assert link(manager, stray, str(uuid4())).status_code == 404


# ---- Finding ----


def test_only_confirmed_vendors_are_offered(app: FastAPI, org: UUID, manager: TestClient) -> None:
    invoice = read(app, org, "D01/invoice")
    read(app, org, "D05/invoice")
    known = confirmed(app, manager, invoice)

    def offered(q: str) -> list[str]:
        found = manager.get("/api/v1/vendors", params={"q": q})
        return [vendor["id"] for vendor in found.json()["items"]]

    for q in ("", "kalpanik", V01[2:12].lower()):
        assert offered(q) == [known]
    assert offered("Chitrakatha") == offered("%") == []


def test_the_document_search_finds_the_linked_vendors_name(
    app: FastAPI, org: UUID, manager: TestClient, clerk: TestClient
) -> None:
    known = confirmed(app, manager, read(app, org, "D01/invoice"))
    answer = perfect_answer("X02/invoice")
    answer["vendor_name"] = {"raw_text": "", "page": 0, "evidence": "", "null_reason": "illegible"}
    stray = str(add_read(app.state.engine, "X02/invoice", org, answer))

    def found() -> set[str]:
        page = manager.get(URL, params={"q": "kalpanik"}).json()
        return {item["id"] for item in page["items"]}

    assert stray not in found()
    link(clerk, stray, known)
    assert stray in found()


# ---- 9. Old results, and documents from before ----


def test_a_new_result_replays_to_the_same_answer(
    app: FastAPI, org: UUID, manager: TestClient
) -> None:
    invoice = read(app, org, "D20/po", "D20/grn-1", "D20/invoice")
    confirmed(app, manager, invoice)
    shown = result(manager, invoice)["run"]
    with Session(app.state.engine) as db:
        scope_to_org(db, org)
        run = db.execute(
            text("SELECT snapshot, limits FROM reconciliation_runs WHERE id = :id"),
            {"id": shown["id"]},
        ).one()
    again = reconcile(ReconInput.model_validate(run[0]), RuleConfig.model_validate(run[1]))
    assert [r.sentence for r in again.reasons] == [r["sentence"] for r in shown["reasons"]]
    assert (again.outcome, again.not_checked) == (shown["outcome"], shown["not_checked"])


def test_0009_queues_every_document_that_was_already_read(second_database: str) -> None:
    config = alembic_config(second_database)
    command.upgrade(config, "0008")
    engine = create_engine(second_database)
    with engine.begin() as conn:
        org_id = conn.scalar(text("INSERT INTO orgs (name) VALUES ('A') RETURNING id"))
        documents = []
        for table in ("invoices", "purchase_orders", "goods_receipts"):
            keys = {"org": org_id, "table": table}
            document = conn.scalar(
                text(
                    "INSERT INTO documents (org_id, doc_type, sha256, file_name, byte_size,"
                    " page_count) VALUES (:org, 'other', :table, 'x', 1, 1) RETURNING id"
                ),
                keys,
            )
            call = conn.scalar(
                text(
                    "INSERT INTO llm_calls (org_id, purpose, provider, model, prompt_version,"
                    " status, cost_usd, is_worst_case, price_version)"
                    " VALUES (:org, 'x', 'x', 'x', 'x', 'ok', 0, false, 'x') RETURNING id"
                ),
                keys,
            )
            run = conn.scalar(
                text(
                    "INSERT INTO extraction_runs (org_id, document_id, llm_call_id, doc_type,"
                    " model, prompt_version, input_hash, stop_reason, answer)"
                    " VALUES (:org, :d, :c, 'x', 'x', 'x', 'x', 'x', 'x') RETURNING id"
                ),
                {**keys, "d": document, "c": call},
            )
            conn.execute(
                text(f"INSERT INTO {table} (org_id, document_id, run_id) VALUES (:org, :d, :r)"),  # noqa: S608
                {**keys, "d": document, "r": run},
            )
            documents.append(str(document))
    command.upgrade(config, "head")
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT type, status, payload, idempotency_key FROM jobs")).all()
    assert {row[2]["document_id"] for row in rows} == set(documents)
    assert {row[:2] for row in rows} == {("reconcile", "queued")}
    assert all(row[3] == f"reconcile:{row[2]['document_id']}:vendors" for row in rows)
    command.downgrade(config, "0008")
    command.upgrade(config, "head")
    engine.dispose()


def test_the_made_up_gstins_are_what_they_claim() -> None:
    for gstin in (V01, V05, V09, NEW_REGISTRATION, OTHER_COMPANY):
        assert parse.to_value("gstin", gstin, []) == gstin
    assert NEW_REGISTRATION[2:12] == V01[2:12] != OTHER_COMPANY[2:12]
