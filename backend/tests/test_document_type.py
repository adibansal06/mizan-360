"""What the API says about a document that was read, and choosing its type (people only)."""

from typing import Any
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session

from mizan import pdf, worker
from mizan.ai import Ai
from mizan.models import AuditEvent, Invoice, Job, PurchaseOrder
from tests.ai import answered, down, make_ai, perfect
from tests.conftest import as_app, csrf
from tests.gold import pdf_bytes, perfect_answer
from tests.pdfs import fitz, joined, scanned
from tests.test_documents import (  # noqa: F401 - fixtures
    URL,
    clerk,
    count,
    error_code,
    stranger,
    upload,
)

D04, PO = "D04/invoice", "D04/po"

pytestmark = pytest.mark.usefixtures("users")


@pytest.fixture(autouse=True)
def small_pictures(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pdf, "page_image", lambda *args: b"\x89PNG" + bytes(20))


def work(app: FastAPI, ai: Ai) -> None:
    while worker.run_once(app.state.engine, worker.job_types(ai)):
        pass


def read(app: FastAPI, client: TestClient, ai: Ai, name: str = D04, doc_type: str = "") -> Any:
    data = pdf_bytes(name)
    document = upload(client, data, doc_type or "invoice").json()["document"]["id"]
    work(app, ai)
    return client.get(f"{URL}/{document}").json()


def as_an_order(app: FastAPI, client: TestClient) -> str:
    """An order that was uploaded as an invoice."""
    answer = {**perfect_answer(D04), "detected_type": "purchase_order"}
    document = read(app, client, make_ai(answered(answer))[0], PO)
    assert document["type_mismatch"]
    result: str = document["id"]
    return result


def choose(client: TestClient, document: str, doc_type: str, **headers: str) -> Any:
    return client.post(
        f"{URL}/{document}/type", json={"doc_type": doc_type}, headers=headers or csrf(client)
    )


def test_every_value_is_shown_with_its_page_evidence_and_doubt(
    app: FastAPI,
    clerk: TestClient,  # noqa: F811
) -> None:
    answer = perfect_answer(D04)
    answer["grand_total"] |= {"raw_text": "₹1.00"}
    document = read(app, clerk, make_ai(answered(answer))[0])
    assert document["status"] == "needs_review"
    fields = {field["name"]: field for field in document["fields"]}
    assert list(fields)[:2] == ["vendor_name", "vendor_gstin"]
    assert fields["grand_total"] == {
        "name": "grand_total", "raw_text": "₹1.00", "value": "1.00", "page": 1,
        "evidence": "₹56,817.00", "confidence": "plausible", "problem": "evidence_not_found",
        "needs_check": True, "correction": None,
    }  # fmt: skip
    first = document["lines"][0]
    assert (first["kind"], first["position"], first["page"]) == ("line", 1, 1)
    assert first["cells"]["qty"]["value"] == "120"
    assert document["unreadable_pages"] == []


def test_an_unreadable_page_is_named(app: FastAPI, clerk: TestClient) -> None:  # noqa: F811
    pages = fitz.open(stream=pdf_bytes(D04))
    pages.new_page()
    document = upload(clerk, pages.tobytes()).json()["document"]["id"]
    work(app, make_ai(perfect(D04))[0])
    found = clerk.get(f"{URL}/{document}").json()
    assert (found["status"], found["unreadable_pages"]) == ("needs_review", [2])


def test_a_turned_page_is_named_and_shown_upright(app: FastAPI, clerk: TestClient) -> None:  # noqa: F811
    data = joined(pdf_bytes(D04), scanned(pdf_bytes(D04), turned=90))
    document = upload(clerk, data).json()["document"]["id"]
    work(app, make_ai(perfect(D04))[0])
    found = clerk.get(f"{URL}/{document}").json()
    assert found["turned_pages"] == [{"page_no": 2, "degrees": 270}]
    assert (found["scanned_pages"], found["unreadable_pages"]) == ([2], [])
    assert clerk.get(f"{URL}/{document}/file").content == data


def test_nothing_was_read_yet(clerk: TestClient) -> None:  # noqa: F811
    document = upload(clerk).json()["document"]["id"]
    found = clerk.get(f"{URL}/{document}").json()
    assert (found["fields"], found["lines"], found["unreadable_pages"]) == ([], [], [])


def test_choosing_the_type_the_ai_saw_reads_the_document_again(
    app: FastAPI,
    clerk: TestClient,  # noqa: F811
    owner_engine: Engine,
    users: dict[str, UUID],
) -> None:
    document = as_an_order(app, clerk)
    response = choose(clerk, document, "purchase_order")
    assert response.status_code == 202
    body = response.json()
    assert (body["doc_type"], body["status"], body["type_mismatch"]) == (
        "purchase_order", "uploaded", False,
    )  # fmt: skip
    ai, provider = make_ai(perfect(PO))
    work(app, ai)
    assert len(provider.requests) == 1
    found = clerk.get(f"{URL}/{document}").json()
    assert (found["status"], found["document_number"]) == ("extracted", "NIS-PO-2318")
    with Session(owner_engine) as db:
        assert db.scalars(select(PurchaseOrder)).one() and not db.scalars(select(Invoice)).all()
        event = db.scalars(select(AuditEvent).where(AuditEvent.action.like("%type%"))).one()
        assert event.action == "document.type_chosen"
        assert event.actor_user_id == users["clerk"]
        assert event.before == {"doc_type": "invoice", "detected_type": "purchase_order"}
        assert event.after == {"doc_type": "purchase_order"}


def test_keeping_the_uploaders_type_costs_nothing(
    app: FastAPI,
    clerk: TestClient,  # noqa: F811
    owner_engine: Engine,
) -> None:
    answer = {**perfect_answer(D04), "detected_type": "purchase_order"}
    document = read(app, clerk, make_ai(answered(answer))[0])["id"]
    assert count(owner_engine, "invoices") == 0
    assert choose(clerk, document, "invoice").status_code == 202
    ai, provider = make_ai()
    work(app, ai)
    assert provider.requests == []
    found = clerk.get(f"{URL}/{document}").json()
    assert (found["status"], found["type_mismatch"]) == ("extracted", False)
    assert count(owner_engine, "invoices") == 1


def test_retry_works_after_a_type_was_chosen(app: FastAPI, clerk: TestClient) -> None:  # noqa: F811
    document = as_an_order(app, clerk)
    choose(clerk, document, "purchase_order")
    work(app, make_ai(down("not_authorised"))[0])
    assert clerk.get(f"{URL}/{document}").json()["failure_reason"] == "ai_not_configured"
    assert clerk.post(f"{URL}/{document}/retry", headers=csrf(clerk)).status_code == 202
    work(app, make_ai(perfect(PO))[0])
    assert clerk.get(f"{URL}/{document}").json()["status"] == "extracted"


def test_a_type_can_be_chosen_only_when_it_is_in_question(
    app: FastAPI,
    clerk: TestClient,  # noqa: F811
    owner_engine: Engine,
) -> None:
    fine = read(app, clerk, make_ai(perfect(D04))[0])["id"]
    assert error_code(choose(clerk, fine, "purchase_order")) == "type_not_in_question"
    document = as_an_order(app, clerk)
    assert error_code(choose(clerk, document, "credit_note")) == "credit_note_not_supported"
    assert choose(clerk, document, "purchase_order").status_code == 202
    again = choose(clerk, document, "invoice")
    assert (again.status_code, error_code(again)) == (409, "type_not_in_question")
    with Session(owner_engine) as db:
        keys = db.scalars(select(Job.idempotency_key).where(Job.idempotency_key.contains(document)))
        assert set(keys) == {f"ingest:{document}", f"ingest:{document}:purchase_order"}


def test_only_people_of_the_same_client_choose(
    app: FastAPI,
    clerk: TestClient,  # noqa: F811
    stranger: TestClient,  # noqa: F811
    use_key: Any,
    owner_engine: Engine,
) -> None:
    document = as_an_order(app, clerk)
    assert choose(stranger, document, "purchase_order").status_code == 404
    with owner_engine.connect() as conn:
        org = conn.scalar(text("SELECT org_id FROM documents WHERE id = :id"), {"id": document})
    use_key(org)
    assert error_code(choose(TestClient(app), document, "invoice", **as_app())) == "human_required"
    assert clerk.get(f"{URL}/{document}").json()["type_mismatch"]
