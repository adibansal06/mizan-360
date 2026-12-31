"""The history of an invoice: who did what and when, without any value."""

import re
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session
from structlog.testing import capture_logs

import mizan
from mizan import audit
from mizan.db import scope_to_org
from mizan.history import KNOWN
from mizan.models import Invoice, User
from tests.conftest import csrf
from tests.test_corrections import change, saved
from tests.test_decisions import (  # noqa: F401 - fixtures
    decide,
    invoice,
    manager,
    org,
)
from tests.test_documents import URL, clerk, stranger  # noqa: F401 - fixtures

pytestmark = pytest.mark.usefixtures("users")

ADDRESS, GSTIN = "accounts@kalpanik.example", "06ZQDCU0000D1ZN"


def add(app: FastAPI, org: UUID, document: str, action: str, by: str | None = None) -> None:  # noqa: F811
    """As the app writes it, but with values that must never come out."""
    with Session(app.state.engine) as db:
        scope_to_org(db, org)
        row = db.scalars(select(Invoice).where(Invoice.document_id == UUID(document))).one()
        actor = db.scalar(select(User).where(User.username == by)) if by else None
        secret = {"address": ADDRESS, "gstin": GSTIN, "was_sent": True}
        audit.record(
            db, action, entity_type="invoice", entity_id=row.id, org_id=org, actor=actor,
            before=secret, after=secret,
        )  # fmt: skip
        db.commit()


def test_who_did_what_the_oldest_first(
    app: FastAPI,
    invoice: str,  # noqa: F811
    clerk: TestClient,  # noqa: F811
    manager: TestClient,  # noqa: F811
) -> None:
    saved(app, clerk, invoice, change("grand_total", "56818.00"))
    assert decide(manager, invoice, decision="hold", reason="Ask Ravi at 9876543210").is_success
    assert decide(manager, invoice, reason="Too many").is_success
    answer = manager.get(f"{URL}/{invoice}/history")
    items = answer.json()["items"]
    assert [(each["action"], each["who"], each["name"]) for each in items] == [
        ("document_vendor_linked", "mizan", None),
        ("document_fields_corrected", "person", "Clerk"),
        ("invoice_hold", "person", "Manager"),
        ("invoice_reject", "person", "Manager"),
    ]
    assert [each["at"] for each in items] == sorted(each["at"] for each in items)
    assert {name for each in items for name in each} == {"action", "who", "name", "at"}
    for secret in ("9876543210", "56818", "Too many", "grand_total"):
        assert secret not in answer.text


def test_no_address_and_no_gstin_and_nothing_unknown(
    app: FastAPI,
    org: UUID,  # noqa: F811
    invoice: str,  # noqa: F811
    manager: TestClient,  # noqa: F811
) -> None:
    for action, by in [
        ("email.settled", "manager"), ("email.sent", None), ("email.sung", None),
        ("investigation.asked", None),
    ]:  # fmt: skip
        add(app, org, invoice, action, by)
    with capture_logs() as logs:
        answer = manager.get(f"{URL}/{invoice}/history")
    assert [(each["action"], each["who"]) for each in answer.json()["items"]][1:] == [
        ("email_settled_as_sent", "person"),
        ("email_sent", "mizan"),
        ("investigation_asked", "program"),
    ]
    assert "@" not in answer.text and GSTIN not in answer.text
    assert [each["action"] for each in logs if each["event"] == "unknown_audit_action"] == [
        "email.sung"
    ]


def test_another_client_sees_none_of_it(invoice: str, stranger: TestClient) -> None:  # noqa: F811
    assert stranger.get(f"{URL}/{invoice}/history").status_code == 404
    assert stranger.get(f"{URL}/{uuid4()}/history", headers=csrf(stranger)).status_code == 404


def test_every_action_that_the_app_writes_about_an_invoice_is_known() -> None:
    source = "".join(
        p.read_text(encoding="utf-8") for p in Path(mizan.__file__).parent.rglob("*.py")
    )
    written = set(re.findall(r'"((?:document|case|email|investigation)\.[a-z_]+)"', source))
    assert len(written) > 10
    assert written <= set(KNOWN)
