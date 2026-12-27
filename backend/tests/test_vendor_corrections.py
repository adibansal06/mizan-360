"""What a corrected GSTIN or name does to the vendor of a document (policy, section 3)."""

import json
from typing import Any
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from mizan.models import AuditEvent, VendorAlias, VendorIdentifier
from tests.extra_cases import NEW_REGISTRATION, OTHER_COMPANY
from tests.gold import perfect_answer
from tests.reading import check_all
from tests.test_corrections import NOTHING, add, change, opened, saved, send, why
from tests.test_decisions import decide, manager, org, read  # noqa: F401 - fixtures
from tests.test_documents import clerk, count, error_code, stranger  # noqa: F401 - fixtures
from tests.test_vendors import V01, V05, codes, confirm, confirmed, link, vendor_of

pytestmark = pytest.mark.usefixtures("users")
# ruff: noqa: F811 - fixtures of other modules

SAME_PAN = NEW_REGISTRATION  # V01's company in another state


def events(engine: Engine, action: str) -> list[AuditEvent]:
    with Session(engine, expire_on_commit=False) as db:
        found = select(AuditEvent).where(AuditEvent.action == action)
        return list(db.scalars(found.order_by(AuditEvent.created_at)))


def identifiers(engine: Engine) -> set[str]:
    with Session(engine) as db:
        return set(db.scalars(select(VendorIdentifier.value)))


# ---- The lookup starts again ----


def test_a_corrected_gstin_changes_the_vendor(
    app: FastAPI, org: UUID, manager: TestClient, clerk: TestClient, owner_engine: Engine
) -> None:
    right = confirmed(app, manager, read(app, org, "D05/invoice"))
    invoice = read(app, org, "D01/po", "D01/grn-1", "D01/invoice")
    wrong = vendor_of(manager, invoice)["vendor"]["id"]
    before = identifiers(owner_engine), count(owner_engine, "vendor_aliases")
    # Typed, and not on this page: it finds a vendor that exists, and adds nothing to it.
    saved(app, clerk, invoice, change("vendor_gstin", V05))
    found = vendor_of(manager, invoice)
    assert (found["vendor"]["id"], found["linked_via"], found["gstin_on_page"]) == (
        right, "gstin", False,
    )  # fmt: skip
    assert (identifiers(owner_engine), count(owner_engine, "vendor_aliases")) == before
    assert codes(manager, invoice)[0] == "vendor_po_mismatch"
    [removed] = events(owner_engine, "document.vendor_unlinked")
    assert (removed.before, removed.after) == ({"vendor_id": wrong}, {"why": "gstin_corrected"})
    assert removed.actor_user_id is not None


def test_a_link_made_by_a_person_stays_only_for_the_same_pan(
    app: FastAPI, org: UUID, manager: TestClient, clerk: TestClient, owner_engine: Engine
) -> None:
    known = confirmed(app, manager, read(app, org, "D01/invoice"))
    stray = read(app, org, "X04/invoice")  # its GSTIN has a wrong check digit
    assert link(clerk, stray, known).status_code == 200
    check_all(app.state.engine)
    saved(app, clerk, stray, change("vendor_gstin", SAME_PAN))
    kept = vendor_of(manager, stray)
    assert (kept["vendor"]["id"], kept["linked_by"]) == (known, "Clerk")
    assert events(owner_engine, "document.vendor_unlinked") == []

    saved(app, clerk, stray, change("vendor_gstin", OTHER_COMPANY))
    gone = vendor_of(manager, stray)
    assert (gone["vendor"], gone["linked_via"], gone["to_confirm"]) == (None, None, None)
    [removed] = events(owner_engine, "document.vendor_unlinked")
    assert (removed.before, removed.after) == ({"vendor_id": known}, {"why": "different_company"})
    assert "vendor_unconfirmed" in why(clerk, stray)


def test_saying_that_no_gstin_is_printed_keeps_a_persons_link(
    app: FastAPI, org: UUID, manager: TestClient, clerk: TestClient
) -> None:
    known = confirmed(app, manager, read(app, org, "D01/invoice"))
    stray = read(app, org, "X04/invoice")
    link(clerk, stray, known)
    check_all(app.state.engine)
    saved(app, clerk, stray, change("vendor_gstin", action="not_printed", reason="A stamp"))
    assert vendor_of(manager, stray)["vendor"]["id"] == known
    other = read(app, org, "D13/invoice-1")  # linked by its GSTIN
    saved(app, clerk, other, change("vendor_gstin", action="not_printed", reason="A stamp"))
    assert vendor_of(manager, other)["vendor"] is None


@pytest.mark.parametrize("how", ["typed", "confirmed"])
def test_a_gstin_that_nobody_can_see_never_gets_into_the_address_book(
    app: FastAPI, org: UUID, manager: TestClient, clerk: TestClient, owner_engine: Engine, how: str
) -> None:
    answer = perfect_answer("D01/invoice")
    answer["vendor_gstin"] = (
        NOTHING
        if how == "typed"
        else answer["vendor_gstin"] | {"raw_text": OTHER_COMPANY, "evidence": OTHER_COMPANY}
    )
    invoice = add(app, org, "D01/invoice", answer)
    assert count(owner_engine, "vendors") == 0
    wanted = change("vendor_gstin", OTHER_COMPANY if how == "typed" else None)
    shown = saved(app, clerk, invoice, wanted)
    assert (
        next(f for f in shown["fields"] if f["name"] == "vendor_gstin")["correction"][
            "found_on_page"
        ]
        is False
    )
    found = vendor_of(manager, invoice)
    assert (found["status"], found["to_confirm"], found["gstin_to_add"]) == ("none", None, None)
    assert count(owner_engine, "vendors") == 0
    assert "TRUST_GATE" not in why(clerk, invoice) and "vendor_unconfirmed" in why(clerk, invoice)


def test_an_unseen_gstin_of_a_known_company_is_not_added_when_linking(
    app: FastAPI, org: UUID, manager: TestClient, clerk: TestClient, owner_engine: Engine
) -> None:
    known = confirmed(app, manager, read(app, org, "D13/invoice-1"))
    invoice = add(
        app, org, "D01/invoice", {**perfect_answer("D01/invoice"), "vendor_gstin": NOTHING}
    )
    saved(app, clerk, invoice, change("vendor_gstin", SAME_PAN))
    found = vendor_of(clerk, invoice)
    assert (found["status"], found["gstin_to_add"], found["can_link"]) == ("suggested", None, True)
    refused = link(manager, invoice, known, add_gstin=SAME_PAN)
    assert (refused.status_code, error_code(refused)) == (409, "vendor_changed")
    assert link(clerk, invoice, known).status_code == 200  # nothing is accepted, so a clerk may
    assert SAME_PAN not in identifiers(owner_engine)


def test_a_gstin_on_the_page_creates_the_vendor(
    app: FastAPI, org: UUID, manager: TestClient, clerk: TestClient, owner_engine: Engine
) -> None:
    invoice = add(
        app, org, "D01/invoice", {**perfect_answer("D01/invoice"), "vendor_gstin": NOTHING}
    )
    saved(app, clerk, invoice, change("vendor_gstin", V01), change("vendor_name", "Never Printed"))
    found = vendor_of(manager, invoice)
    assert (found["status"], found["to_confirm"]["gstins"]) == ("not_confirmed", [V01])
    # The name isn't on the page, so it isn't saved to the vendor either.
    assert (found["vendor"]["name"], count(owner_engine, "vendor_aliases")) == (None, 0)


def test_the_buyers_own_gstin_is_never_a_supplier(
    app: FastAPI, org: UUID, manager: TestClient, clerk: TestClient, owner_engine: Engine
) -> None:
    invoice = read(app, org, "D01/invoice")
    buyer = perfect_answer("D01/invoice")["buyer_gstin"]["raw_text"]
    saved(app, clerk, invoice, change("vendor_gstin", buyer))
    found = vendor_of(manager, invoice)
    assert (found["vendor"], found["usable_gstin"]) == (None, None)
    assert buyer not in identifiers(owner_engine)
    # And when the buyer's is corrected, the supplier's becomes usable.
    both = {**perfect_answer("D13/invoice-1")}
    both["buyer_gstin"] = both["vendor_gstin"]
    other = add(app, org, "D13/invoice-1", both)
    assert vendor_of(manager, other)["vendor"] is None
    saved(app, clerk, other, change("buyer_gstin", buyer))
    assert vendor_of(manager, other)["vendor"]["gstins"] == [V01]


def test_a_corrected_name_also_corrects_a_new_vendor(
    app: FastAPI, org: UUID, manager: TestClient, clerk: TestClient, owner_engine: Engine
) -> None:
    """Otherwise a Finance Manager would accept the misread name."""
    answer = perfect_answer("D01/invoice")
    right = answer["vendor_name"]["raw_text"]
    answer["vendor_name"] = answer["vendor_name"] | {"raw_text": "Kalpanik Fast"}
    invoice = add(app, org, "D01/invoice", answer)
    assert vendor_of(manager, invoice)["to_confirm"]["name"] == "Kalpanik Fast"
    saved(app, clerk, invoice, change("vendor_name", right))
    assert vendor_of(manager, invoice)["to_confirm"]["name"] == right


# ---- An unconfirmed vendor that no document uses any more ----


def abandoned(app: FastAPI, org: UUID, clerk: TestClient) -> str:
    """X01's vendor, after its only document turned out to be of another company."""
    first = read(app, org, "X01/invoice")
    saved(app, clerk, first, change("vendor_gstin", OTHER_COMPANY))
    return first


def test_an_unused_new_vendor_is_offered_nowhere(
    app: FastAPI, org: UUID, manager: TestClient, clerk: TestClient, owner_engine: Engine
) -> None:
    abandoned(app, org, clerk)
    assert NEW_REGISTRATION in identifiers(owner_engine)
    typed = add(
        app, org, "D13/invoice-1", {**perfect_answer("D13/invoice-1"), "vendor_gstin": NOTHING}
    )
    saved(app, clerk, typed, change("vendor_gstin", NEW_REGISTRATION))  # not on this page
    found = vendor_of(manager, typed)
    assert (found["vendor"], found["suggestions"], found["to_confirm"]) == (None, [], None)
    listed = manager.get("/api/v1/vendors").json()["items"]
    assert listed == []


def test_taking_over_an_unused_vendor_shows_the_gstin_that_is_on_no_document(
    app: FastAPI, org: UUID, manager: TestClient, clerk: TestClient, owner_engine: Engine
) -> None:
    abandoned(app, org, clerk)
    invoice = read(app, org, "D01/po", "D01/grn-1", "D01/invoice")  # the same PAN
    found = vendor_of(manager, invoice)
    assert found["status"] == "not_confirmed"
    accepted = found["to_confirm"]
    assert accepted["gstins"] == sorted([V01, NEW_REGISTRATION])
    assert accepted["gstins_on_no_document"] == [NEW_REGISTRATION]
    assert accepted["name"] == perfect_answer("D01/invoice")["vendor_name"]["raw_text"]

    # Another document shows that GSTIN now. What the manager saw is no longer true.
    read(app, org, "X01/invoice")
    late = confirm(manager, invoice, accepted=accepted)
    assert (late.status_code, error_code(late)) == (409, "vendor_changed")
    assert vendor_of(manager, invoice)["to_confirm"]["gstins_on_no_document"] == []
    assert confirm(manager, invoice).status_code == 200


def test_documents_that_waited_for_the_old_vendor_are_looked_at_again(
    app: FastAPI, org: UUID, manager: TestClient, clerk: TestClient
) -> None:
    first = read(app, org, "X01/invoice")
    waiting = read(app, org, "D01/invoice")  # only suggested: the same PAN, another GSTIN
    assert vendor_of(manager, waiting)["status"] == "suggested"
    saved(app, clerk, first, change("vendor_gstin", OTHER_COMPANY))
    found = vendor_of(manager, waiting)
    assert (found["status"], found["linked_via"]) == ("not_confirmed", "gstin")


def test_a_decided_invoice_keeps_its_vendor(
    app: FastAPI, org: UUID, manager: TestClient, clerk: TestClient
) -> None:
    invoice = read(app, org, "D01/invoice")
    current = vendor_of(manager, invoice)["vendor"]["id"]
    assert decide(manager, invoice).status_code == 201
    refused = send(clerk, invoice, change("vendor_gstin", OTHER_COMPANY))
    assert (refused.status_code, error_code(refused)) == (409, "already_decided")
    assert vendor_of(manager, invoice)["vendor"]["id"] == current


def test_an_old_screen_cannot_save_after_the_vendor_changed(
    app: FastAPI, org: UUID, manager: TestClient, clerk: TestClient
) -> None:
    known = confirmed(app, manager, read(app, org, "D01/invoice"))
    stray = read(app, org, "X04/invoice")
    version = opened(clerk, stray)["version"]
    assert link(manager, stray, known).status_code == 200
    late = send(clerk, stray, change("due_date", "2026-12-01"), version=version)
    assert (late.status_code, error_code(late)) == (409, "document_changed")


# ---- Two small vendor items ----


def test_a_new_vendor_with_the_name_of_a_known_one_gets_a_warning(
    app: FastAPI, org: UUID, manager: TestClient
) -> None:
    fake = read(app, org, "X03/invoice")  # V01's name, another company
    assert vendor_of(manager, fake)["look_alikes"] == []  # V01 isn't known yet
    known = confirmed(app, manager, read(app, org, "D01/invoice"))
    found = vendor_of(manager, fake)
    [alike] = found["look_alikes"]
    assert (alike["id"], alike["gstins"]) == (known, [V01])
    assert found["to_confirm"]["gstins"] == [OTHER_COMPANY]
    assert confirm(manager, fake).status_code == 200  # it warns, and doesn't block
    assert vendor_of(manager, fake)["look_alikes"] == []  # there is nothing left to confirm


def test_an_earlier_reason_stays_in_the_history(
    app: FastAPI, org: UUID, manager: TestClient, clerk: TestClient, owner_engine: Engine
) -> None:
    one = confirmed(app, manager, read(app, org, "D01/invoice"))
    two = confirmed(app, manager, read(app, org, "D05/invoice"))
    stray = read(app, org, "X02/invoice")
    link(clerk, stray, one, reason=f"Same letterhead as {V01}")
    link(clerk, stray, two, current_vendor_id=one, reason="Called them")
    reasons = [
        e.after["reason"]
        for e in events(owner_engine, "document.vendor_linked")
        if e.after and "reason" in e.after
    ]
    assert reasons == ["Same letterhead as [GSTIN]", "Called them"]  # masked, as everywhere
    everything: list[Any] = [
        [e.before, e.after] for e in events(owner_engine, "document.fields_corrected")
    ]
    assert V01 not in json.dumps(everything)


def test_the_wrong_name_of_an_unseen_gstin_is_no_alias(
    app: FastAPI, org: UUID, manager: TestClient, clerk: TestClient, owner_engine: Engine
) -> None:
    confirmed(app, manager, read(app, org, "D05/invoice"))
    invoice = add(
        app, org, "D01/invoice", {**perfect_answer("D01/invoice"), "vendor_gstin": NOTHING}
    )
    saved(app, clerk, invoice, change("vendor_gstin", V05))
    assert vendor_of(manager, invoice)["status"] == "confirmed"
    with Session(owner_engine) as db:
        assert len(db.scalars(select(VendorAlias.name)).all()) == 1
