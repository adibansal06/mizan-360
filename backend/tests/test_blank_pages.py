"""A Finance Manager says that a scanned page is blank (policy, section 6)."""

from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text
from sqlalchemy.exc import IntegrityError, ProgrammingError
from sqlalchemy.orm import Session

from mizan.models import AuditEvent
from mizan.policy import Role
from tests.conftest import as_app, csrf
from tests.reading import add_read, check_all
from tests.test_clear_and_approve import pay, refused, second  # noqa: F401 - a fixture
from tests.test_corrections import opened
from tests.test_decisions import manager, org, read, result  # noqa: F401 - fixtures
from tests.test_documents import URL, clerk, count, stranger  # noqa: F401 - fixtures
from tests.test_vendors import confirmed

pytestmark = pytest.mark.usefixtures("users")
# ruff: noqa: F811 - fixtures of other modules


def add_page(owner: Engine, org: UUID, document: str, page_no: int = 2, words: str = "") -> None:
    with owner.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO document_pages (org_id, document_id, page_no, text, text_source,"
                " words, image) VALUES (:o, :d, :n, :t, 'ocr', '[]', 'x')"
            ),
            {"o": org, "d": document, "n": page_no, "t": words},
        )


def mark(client: TestClient, document: str, page_no: int = 2, **more: Any) -> Any:
    headers = more.pop("headers", None) or csrf(client)
    body = {"version": more.pop("version", None) or opened(client, document)["version"], **more}
    return client.post(f"{URL}/{document}/pages/{page_no}/blank", json=body, headers=headers)


@pytest.fixture
def scanned(app: FastAPI, org: UUID, second: TestClient, owner_engine: Engine) -> str:
    """D01, whose invoice has an empty back page."""
    read(app, org, "D01/po", "D01/grn-1")
    invoice = str(add_read(app.state.engine, "D01/invoice", org))
    add_page(owner_engine, org, invoice)
    check_all(app.state.engine)
    confirmed(app, second, invoice)
    return invoice


def test_a_blank_page_no_longer_keeps_the_invoice_in_review(
    app: FastAPI, scanned: str, manager: TestClient, clerk: TestClient, owner_engine: Engine,
    users: dict[Role, UUID],
) -> None:  # fmt: skip
    before = result(manager, scanned)["run"]
    assert [reason["rule"] for reason in before["reasons"]] == ["TRUST_GATE"]
    version = opened(manager, scanned)["version"]
    done = mark(manager, scanned)
    assert done.status_code == 200, done.text
    shown = done.json()
    assert (shown["unreadable_pages"], shown["version"]) == ([], version + 1)
    assert [(p["page_no"], p["by"]) for p in shown["blank_pages"]] == [(2, "Manager")]
    assert shown["check_status"] == "waiting"
    check_all(app.state.engine)
    assert result(manager, scanned)["run"]["outcome"] == "MATCHED"
    with Session(owner_engine) as db:
        event = db.scalars(
            select(AuditEvent).where(AuditEvent.action == "document.page_marked_blank")
        ).one()
        assert (event.actor_user_id, event.after) == (users[Role.MANAGER], {"page_no": 2})
    assert pay(clerk, scanned, "cleared").status_code == 201


def test_on_an_order_it_checks_the_invoice_again(
    app: FastAPI, org: UUID, manager: TestClient, second: TestClient, owner_engine: Engine
) -> None:
    order = read(app, org, "D01/po")
    add_page(owner_engine, org, order)
    invoice = read(app, org, "D01/grn-1", "D01/invoice")
    confirmed(app, second, invoice)
    assert result(manager, invoice)["run"]["outcome"] == "NEEDS_REVIEW"
    assert mark(manager, order).status_code == 200
    check_all(app.state.engine)
    assert result(manager, invoice)["run"]["outcome"] == "MATCHED"


def test_not_after_an_invoice_that_uses_it_was_decided(
    app: FastAPI, org: UUID, manager: TestClient, second: TestClient, owner_engine: Engine
) -> None:
    order = read(app, org, "D01/po")
    add_page(owner_engine, org, order)
    invoice = read(app, org, "D01/grn-1", "D01/invoice")
    confirmed(app, second, invoice)
    assert pay(manager, invoice, "approve_as_invoiced").status_code == 201
    assert refused(mark(manager, order)) == (409, "already_decided")
    assert count(owner_engine, "blank_pages") == 0


def test_only_a_finance_manager_of_the_same_client(
    app: FastAPI, org: UUID, scanned: str, clerk: TestClient, stranger: TestClient, use_key: Any,
    owner_engine: Engine,
) -> None:  # fmt: skip
    assert refused(mark(clerk, scanned)) == (403, "forbidden")
    with owner_engine.begin() as conn:
        conn.execute(text("UPDATE users SET role = 'manager' WHERE username = 'stranger'"))
    assert mark(stranger, scanned, version=1).status_code == 404
    use_key(org)
    program = TestClient(app)
    done = mark(program, scanned, version=1, headers=as_app())
    assert refused(done) == (403, "human_required")
    assert count(owner_engine, "blank_pages") == 0


def test_only_a_page_without_readable_text(
    app: FastAPI, org: UUID, scanned: str, manager: TestClient, owner_engine: Engine
) -> None:
    assert refused(mark(manager, scanned, 1)) == (409, "page_has_text")
    assert mark(manager, scanned, 3).status_code == 404
    assert mark(manager, scanned).status_code == 200
    assert refused(mark(manager, scanned)) == (409, "already_blank")
    assert count(owner_engine, "blank_pages") == 1


def test_never_the_whole_document(scanned: str, manager: TestClient, owner_engine: Engine) -> None:
    with owner_engine.begin() as conn:
        conn.execute(text("UPDATE document_pages SET text = '' WHERE document_id = :d"),
                     {"d": scanned})  # fmt: skip
    assert refused(mark(manager, scanned)) == (409, "whole_document")
    assert count(owner_engine, "blank_pages") == 0


def test_an_older_version_is_refused(scanned: str, manager: TestClient) -> None:
    version = opened(manager, scanned)["version"]
    assert refused(mark(manager, scanned, version=version - 1)) == (409, "document_changed")


def test_the_database_keeps_it_and_keeps_clients_apart(
    app: FastAPI, org: UUID, scanned: str, manager: TestClient, users: dict[Role, UUID],
    owner_engine: Engine,
) -> None:  # fmt: skip
    assert mark(manager, scanned).status_code == 200
    with owner_engine.begin() as conn:
        other = conn.scalar(text("INSERT INTO orgs (name) VALUES ('Other') RETURNING id"))
    engine = app.state.engine
    add = text("INSERT INTO blank_pages (document_id, page_no, marked_by) VALUES (:d, :n, :u)")
    for as_org, page_no in ((other, 2), (org, 9), (org, 2)):  # not theirs, no such page, twice
        with engine.connect() as conn:
            conn.execute(text("SELECT set_config('app.org_id', :o, true)"), {"o": str(as_org)})
            if as_org == other:
                assert conn.scalar(text("SELECT count(*) FROM blank_pages")) == 0
            with pytest.raises(IntegrityError):
                conn.execute(add, {"d": scanned, "n": page_no, "u": users[Role.MANAGER]})
    for statement in ("UPDATE blank_pages SET page_no = 1", "DELETE FROM blank_pages"):
        with engine.connect() as conn, pytest.raises(ProgrammingError, match="permission denied"):
            conn.execute(text(statement))
    assert mark(manager, str(uuid4()), version=1).status_code == 404
