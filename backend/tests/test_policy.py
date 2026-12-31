"""Who may do what: docs/RECONCILIATION_POLICY.md section 6 and PRODUCT_REQUIREMENTS section 1."""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from typing import Any
from uuid import UUID

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select, text
from sqlalchemy.orm import Session

from mizan.auth import ClientApp, require
from mizan.chunks import CHUNKER_VERSION
from mizan.emails.facts import About
from mizan.emails.write import body, sha256
from mizan.models import (
    Approval,
    Case,
    Discrepancy,
    Document,
    DocumentBlob,
    DocumentPage,
    EmailMessage,
    ExtractedField,
    ExtractionRun,
    Invoice,
    Job,
    LlmCall,
    OauthCredential,
    ReconciliationRun,
    RuleConfigVersion,
    SheetSyncRecord,
    TextChunk,
    TrackerConnection,
    Vendor,
    VendorContact,
    VendorIdentifier,
)
from mizan.policy import CLIENT_APP_PERMISSIONS, Permission, Role, is_allowed
from mizan.policy_config import DEFAULT_POLICY
from mizan.reconciliation import runs
from mizan.tracker import layout_of
from tests.conftest import PASSWORD, as_app, csrf, log_in
from tests.google import ACCOUNT, REFRESH_TOKEN, FakeGoogle
from tests.pdfs import make_pdf
from tests.sheet import ADDED, FILE, HEADERS

pytestmark = pytest.mark.usefixtures("users")

CLERK, MANAGER, ADMIN = Role.CLERK, Role.MANAGER, Role.ADMIN

EXPECTED = {
    Permission.UPLOAD_DOCUMENTS: {CLERK, MANAGER},
    Permission.READ_RECORDS: {CLERK, MANAGER, ADMIN},
    Permission.RUN_INVESTIGATION: {CLERK, MANAGER},
    Permission.WORK_CASES: {CLERK, MANAGER},
    Permission.CLEAR_MATCHED: {CLERK, MANAGER},
    Permission.CLEAR_DUPLICATE: {CLERK, MANAGER},
    Permission.SEND_EMAIL: {CLERK, MANAGER},
    Permission.DECIDE_HELD: {MANAGER},
    Permission.CONFIRM_VENDOR: {MANAGER},
    Permission.EDIT_VENDOR_CONTACTS: {MANAGER},
    Permission.SKIP_RECEIPT: {MANAGER},
    Permission.MARK_BLANK_PAGE: {MANAGER},
    Permission.EDIT_POLICY: {MANAGER, ADMIN},
    Permission.MANAGE_USERS: {ADMIN},
    Permission.CONNECT_GOOGLE: {ADMIN},
    Permission.SEE_HEALTH: {ADMIN},
    Permission.ASK_QUESTIONS: {CLERK, MANAGER, ADMIN},
}


@dataclass(frozen=True)
class Access:
    roles: frozenset[Role]
    apps: bool  # may a client app with the right scope call it?
    form: bool = False  # send an upload form
    body: dict[str, Any] | None = field(default=None, hash=False)  # send this as JSON
    new_vendor: bool = False  # the document is linked to a vendor that nobody has confirmed
    type_known: bool = False  # nobody has to choose the document's type
    email: str | None = None  # there is an email to the vendor, in this state
    sync: str | None = None  # the invoice was put on hold, and this is how far the tracker is


DOCUMENT = "/api/v1/documents/{document_id}"
GOOGLE = "/api/v1/integrations/google"
TRACKER = "/api/v1/integrations/tracker"
LAYOUT = layout_of([HEADERS + ADDED])
UPLOADERS = frozenset({CLERK, MANAGER})
RUN_ID = UUID("00000000-0000-4000-8000-0000000000aa")
VENDOR_ID = UUID("00000000-0000-4000-8000-0000000000bb")
CONTACT_ID = UUID("00000000-0000-4000-8000-0000000000cc")
EMAIL_ID = UUID("00000000-0000-4000-8000-0000000000dd")
QUESTION_ID = UUID("00000000-0000-4000-8000-0000000000ee")  # and its conversation
CONTACTS = "/api/v1/vendors/{vendor_id}/contacts"
EMAILS = f"{DOCUMENT}/emails"
EMAIL_TO = "x@y.example"
EMAIL_ABOUT = About(vendor="X", invoice="1", order=None, receipts=[], problems=[])
EMAIL_BODY = body(EMAIL_ABOUT, "x", "MZ-22222", "Manager")
EMAIL_SHA = sha256(EMAIL_TO, "x", EMAIL_BODY)
GSTIN = "03ZQACK0000A1ZC"


CALLERS = ["nobody", *(role.value for role in Role), "app with all scopes", "app with no scopes"]

# Every API route and who may call it. A new route fails the first test until it is listed here.
PUBLIC = {("post", "/api/v1/auth/login")}
HEALTH = {("get", "/healthz"), ("get", "/readyz")}
ROUTES = {
    ("get", "/api/v1/auth/me"): Access(frozenset(Role), apps=False),
    ("post", "/api/v1/auth/logout"): Access(frozenset(Role), apps=False),
    ("post", "/api/v1/auth/password"): Access(
        frozenset(Role),
        apps=False,
        body={"current_password": PASSWORD, "new_password": "another long password"},
    ),
    ("get", "/api/v1/users"): Access(frozenset({ADMIN}), apps=False),
    ("post", "/api/v1/documents"): Access(UPLOADERS, apps=True, form=True),
    ("get", "/api/v1/documents"): Access(frozenset(Role), apps=True),
    ("get", "/api/v1/documents/counts"): Access(frozenset(Role), apps=True),
    ("get", "/api/v1/documents/vendors"): Access(frozenset(Role), apps=True),
    ("get", "/api/v1/home"): Access(frozenset(Role), apps=True),
    ("get", "/api/v1/ops/summary"): Access(frozenset({ADMIN}), apps=False),
    ("post", "/api/v1/questions"): Access(
        frozenset(Role), apps=False, body={"question": "Which invoices are on hold?"}
    ),
    ("get", "/api/v1/questions/conversations/{conversation_id}"): Access(
        frozenset(Role), apps=False
    ),
    ("post", "/api/v1/questions/{question_id}/retry"): Access(frozenset(Role), apps=False),
    ("get", "/api/v1/limits"): Access(frozenset(Role), apps=False),
    ("post", "/api/v1/limits"): Access(
        frozenset({MANAGER, ADMIN}),
        apps=False,
        body={"version": 1, "reason": "x", "limits": {**DEFAULT_POLICY, "price_pct": "2"}},
    ),
    ("get", DOCUMENT): Access(frozenset(Role), apps=True),
    ("get", f"{DOCUMENT}/file"): Access(frozenset(Role), apps=True),
    ("get", f"{DOCUMENT}/pages/{{page_no}}/image"): Access(frozenset(Role), apps=True),
    ("post", f"{DOCUMENT}/retry"): Access(UPLOADERS, apps=True),
    ("post", f"{DOCUMENT}/type"): Access(UPLOADERS, apps=False, body={"doc_type": "invoice"}),
    ("get", f"{DOCUMENT}/result"): Access(frozenset(Role), apps=True),
    ("get", f"{DOCUMENT}/history"): Access(frozenset(Role), apps=True),
    ("get", f"{DOCUMENT}/investigation"): Access(frozenset(Role), apps=True),
    ("post", f"{DOCUMENT}/investigation"): Access(UPLOADERS, apps=True),
    ("post", f"{DOCUMENT}/decisions"): Access(
        frozenset({MANAGER}),
        apps=False,
        body={"run_id": str(RUN_ID), "decision": "hold", "reason": "x"},
    ),
    ("patch", f"{DOCUMENT}/fields"): Access(
        UPLOADERS,
        apps=False,
        type_known=True,
        body={"version": 1, "changes": [{"name": "vendor_name", "action": "confirm"}]},
    ),
    ("post", f"{DOCUMENT}/pages/{{page_no}}/blank"): Access(
        frozenset({MANAGER}), apps=False, type_known=True, body={"version": 1}
    ),
    ("post", f"{DOCUMENT}/sync/retry"): Access(UPLOADERS, apps=False, sync="failed"),
    ("post", f"{DOCUMENT}/sync/resolve"): Access(
        UPLOADERS, apps=False, sync="conflict", body={"choice": "use_mizan", "attempt": 1}
    ),
    ("get", "/api/v1/vendors"): Access(frozenset(Role), apps=True),
    ("get", CONTACTS): Access(frozenset(Role), apps=False),
    ("post", CONTACTS): Access(frozenset({MANAGER}), apps=False, body={"email": "a@b.example"}),
    ("delete", f"{CONTACTS}/{{contact_id}}"): Access(
        frozenset({MANAGER}), apps=False, email="draft"
    ),
    ("get", EMAILS): Access(frozenset(Role), apps=False, email="draft"),
    ("post", EMAILS): Access(UPLOADERS, apps=False, email="draft", body={"run_id": str(RUN_ID)}),
    ("patch", f"{EMAILS}/{{email_id}}"): Access(
        UPLOADERS, apps=False, email="draft", body={"version": 1, "text": "x"}
    ),
    ("post", f"{EMAILS}/{{email_id}}/confirm"): Access(
        UPLOADERS, apps=False, email="confirmed", body={"version": 1, "sha256": EMAIL_SHA}
    ),
    ("post", f"{EMAILS}/{{email_id}}/send"): Access(
        UPLOADERS, apps=False, email="confirmed", body={"sha256": EMAIL_SHA}
    ),
    ("post", f"{EMAILS}/{{email_id}}/settle"): Access(
        UPLOADERS, apps=False, email="unknown", body={"version": 1, "was_sent": True}
    ),
    ("get", "/api/v1/policies"): Access(frozenset(Role), apps=True),
    ("get", "/api/v1/policies/{policy_id}"): Access(frozenset(Role), apps=True),
    ("post", "/api/v1/policies/search"): Access(
        frozenset(Role), apps=True, body={"question": "freight"}
    ),
    ("get", GOOGLE): Access(frozenset({ADMIN}), apps=False),
    ("post", f"{GOOGLE}/connect"): Access(frozenset({ADMIN}), apps=False),
    ("get", f"{GOOGLE}/callback"): Access(frozenset({ADMIN}), apps=False),
    ("post", f"{GOOGLE}/disconnect"): Access(frozenset({ADMIN}), apps=False),
    ("post", f"{GOOGLE}/picker-token"): Access(frozenset({ADMIN}), apps=False),
    ("get", TRACKER): Access(frozenset({ADMIN}), apps=False),
    ("post", f"{TRACKER}/check"): Access(
        frozenset({ADMIN}), apps=False, body={"spreadsheet_id": FILE}
    ),
    ("post", f"{TRACKER}/prepare"): Access(
        frozenset({ADMIN}),
        apps=False,
        body={"spreadsheet_id": FILE, "sheet_id": 7, "fingerprint": LAYOUT.fingerprint},
    ),
    ("post", f"{TRACKER}/link"): Access(frozenset({ADMIN}), apps=False),
    ("post", f"{TRACKER}/send-missing"): Access(frozenset({ADMIN}), apps=False),
    ("get", f"{DOCUMENT}/vendor"): Access(frozenset(Role), apps=True),
    ("post", f"{DOCUMENT}/vendor/link"): Access(
        UPLOADERS, apps=False, body={"vendor_id": str(VENDOR_ID), "current_vendor_id": None}
    ),
    ("post", f"{DOCUMENT}/vendor/confirm"): Access(
        frozenset({MANAGER}),
        apps=False,
        new_vendor=True,
        body={
            "accepted": {
                "vendor_id": str(VENDOR_ID),
                "name": "X",
                "gstins": [GSTIN],
                "gstins_on_no_document": [],
                "pan": GSTIN[2:12],
            }
        },
    ),
}


# A stored snapshot in which nothing was found.
SNAPSHOT: dict[str, Any] = {
    "invoice_id": str(RUN_ID), "number": "1", "po_reference": None,
    "currency": None, "lines": [], "vendor_confirmed": False, "orders_found": 0, "order": None,
    "receipts": [], "earlier": [],
}  # fmt: skip


def add_failed_document(engine: Engine, new_vendor: bool = False, type_known: bool = False) -> UUID:
    """With everything the routes above need: a file, a page, a failed job and an open case."""
    with Session(engine) as db, db.begin():
        org_id = db.scalars(text("SELECT id FROM orgs")).one()
        document = Document(
            org_id=org_id,
            doc_type="invoice",
            status="failed",
            failure_reason="internal_error",
            # so that its type can be chosen
            detected_type=None if type_known else "purchase_order",
            sha256="0" * 64,
            file_name="x.pdf",
            byte_size=1,
            page_count=1,
        )
        db.add(document)
        db.flush()
        key = {"org_id": org_id, "document_id": document.id}
        db.add(DocumentBlob(**key, content=b"x"))
        db.add(DocumentPage(**key, page_no=1, text="", text_source="file", words=[], image=b"x"))
        readable = "Tax invoice for ball bearings and other parts, page two of two"
        db.add(
            DocumentPage(**key, page_no=2, text=readable, text_source="file", words=[], image=b"x")
        )
        db.add(
            Job(
                org_id=org_id,
                type="ingest",
                payload={},
                idempotency_key=f"ingest:{document.id}",
                status="failed",
            )
        )
        _add_result(db, org_id, document.id, GSTIN if new_vendor else None)
        _add_vendor(db, document, new_vendor)
        return document.id


def add_policy(engine: Engine) -> UUID:
    with Session(engine) as db, db.begin():
        org_id = db.scalars(text("SELECT id FROM orgs")).one()
        document = Document(
            org_id=org_id, doc_type="policy", sha256="1" * 64, file_name="p.pdf", byte_size=1,
            page_count=1,
        )  # fmt: skip
        db.add(document)
        db.flush()
        db.add(
            TextChunk(
                org_id=org_id, document_id=document.id, chunker_version=CHUNKER_VERSION,
                position=1, page_no=1, title="x", heading="1. x", text="Freight.",
                document_version=1, valid_from=date(2026, 4, 1),
            )
        )  # fmt: skip
        return document.id


def add_google(engine: Engine, fake: FakeGoogle) -> None:
    """A connection and a prepared tracker, as if an admin had made them."""
    fake.tab.grid, fake.tab.columns = [HEADERS + ADDED], 12
    with Session(engine) as db, db.begin():
        admin = db.execute(text("SELECT id, org_id FROM users WHERE role = 'admin'")).one()
        db.add(
            OauthCredential(
                org_id=admin.org_id, status="connected", account_id="1", account_email=ACCOUNT,
                refresh_token_encrypted=fake.google.encrypt(REFRESH_TOKEN), connected_by=admin.id,
            )
        )  # fmt: skip
        db.add(
            TrackerConnection(
                org_id=admin.org_id, spreadsheet_id=FILE, spreadsheet_name="x", sheet_id=7,
                sheet_title=fake.tab.title, column_map=dict(LAYOUT.columns),
                header_fingerprint=LAYOUT.fingerprint, prepared_by=admin.id,
            )
        )  # fmt: skip


def add_hold(engine: Engine, status: str) -> None:
    """A decision about the invoice above, on its way into the tracker."""
    with Session(engine) as db, db.begin():
        case = db.scalars(select(Case)).one()
        manager = db.scalar(text("SELECT id FROM users WHERE role = 'manager'"))
        hold = Approval(
            org_id=case.org_id, case_id=case.id, invoice_id=case.invoice_id, run_id=RUN_ID,
            outcome="HOLD", decision="hold", reason="x", decided_by=manager,
        )  # fmt: skip
        db.add(hold)
        db.flush()
        tracker = db.scalars(select(TrackerConnection)).one()
        db.add(
            SheetSyncRecord(
                org_id=case.org_id, connection_id=tracker.id, case_id=case.id, decision_id=hold.id,
                status=status,
            )
        )  # fmt: skip


def add_question(engine: Engine, person: UUID) -> None:
    """That failed, in a conversation of this person."""
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO ask_questions (id, org_id, conversation_id, asked_by, question, state,"
                " error, finished_at) SELECT :id, org_id, :id, id, 'x', 'failed', 'ai_unavailable',"
                " now() FROM users WHERE id = :person"
            ),
            {"id": QUESTION_ID, "person": person},
        )


def add_email(engine: Engine, state: str) -> None:
    """An email about the result above, to an address of the vendor."""
    with Session(engine) as db, db.begin():
        invoice = db.scalars(select(Invoice)).one()
        document = db.get_one(Document, invoice.document_id)
        document.vendor_id, document.vendor_linked_via = VENDOR_ID, "gstin"
        document.vendor_linked_at = func.now()
        manager = db.scalar(text("SELECT id FROM users WHERE role = 'manager'"))
        db.add(
            VendorContact(
                id=CONTACT_ID, org_id=invoice.org_id, vendor_id=VENDOR_ID, email=EMAIL_TO,
                added_by=manager,
            )
        )  # fmt: skip
        db.flush()
        email = EmailMessage(
            id=EMAIL_ID, org_id=invoice.org_id, invoice_id=invoice.id, run_id=RUN_ID,
            contact_id=CONTACT_ID, reference="MZ-22222", request="explain", state=state,
            about=EMAIL_ABOUT.model_dump(mode="json"), subject="x", text="x", written_by="template",
            created_by=manager,
        )  # fmt: skip
        if state != "draft":
            email.recipient, email.body, email.sha256 = EMAIL_TO, EMAIL_BODY, EMAIL_SHA
            email.confirmed_by, email.confirmed_at = manager, func.now()
        if state == "unknown":
            email.sent_by, email.sending_at = manager, func.now()
        db.add(email)


def _add_vendor(db: Session, document: Document, is_new: bool) -> None:
    manager = db.scalar(text("SELECT id FROM users WHERE role = 'manager'"))
    vendor = Vendor(id=VENDOR_ID, org_id=document.org_id, name="X")
    if not is_new:
        vendor.status, vendor.confirmed_by, vendor.confirmed_at = "confirmed", manager, func.now()
    db.add(vendor)
    db.flush()
    if is_new:
        for kind, value in (("gstin", GSTIN), ("pan", GSTIN[2:12])):
            db.add(
                VendorIdentifier(
                    org_id=document.org_id, vendor_id=vendor.id, kind=kind, value=value
                )
            )
        document.vendor_id, document.vendor_linked_via = vendor.id, "gstin"
        document.vendor_linked_at = func.now()


def _add_result(db: Session, org_id: UUID, document_id: UUID, gstin: str | None) -> None:
    call = LlmCall(
        org_id=org_id, purpose="x", provider="x", model="x", prompt_version="x", status="ok",
        cost_usd=0, is_worst_case=False, price_version="x",
    )  # fmt: skip
    policy = RuleConfigVersion(
        org_id=org_id, version=1, params=DEFAULT_POLICY, is_system_default=True
    )
    db.add_all([call, policy])
    db.flush()
    read = ExtractionRun(
        org_id=org_id, document_id=document_id, llm_call_id=call.id, doc_type="invoice", model="x",
        prompt_version="x", input_hash="x", stop_reason="x", answer="x", problems=["x"],
    )  # fmt: skip
    db.add(read)
    db.flush()
    for name, value in (("vendor_name", "X"), ("vendor_gstin", gstin), ("document_number", "1")):
        db.add(
            ExtractedField(
                org_id=org_id, run_id=read.id, name=name, value=value,
                confidence="verified" if value else "missing", needs_check=False,
            )
        )  # fmt: skip
    invoice = Invoice(org_id=org_id, document_id=document_id, vendor_gstin=gstin, run_id=read.id)
    db.add(invoice)
    db.flush()
    db.add(
        ReconciliationRun(
            id=RUN_ID, org_id=org_id, invoice_id=invoice.id, run_no=1, rule_config_id=policy.id,
            outcome="HOLD", snapshot=SNAPSHOT, snapshot_hash="x",
            engine_version="1", limits=DEFAULT_POLICY, not_checked=[],
        )
    )  # fmt: skip
    db.flush()
    db.add(
        Discrepancy(
            org_id=org_id, run_id=RUN_ID, position=1, outcome="HOLD", code="awaiting_receipt",
            rule_version="1", values={}, limits={}, sentence="x",
        )
    )  # fmt: skip
    db.add(Case(org_id=org_id, invoice_id=invoice.id))


def test_permission_matrix_matches_the_policy_document() -> None:
    actual = {p: {r for r in Role if is_allowed(r, p)} for p in Permission}
    assert actual == EXPECTED


def test_every_route_is_listed_here(app: FastAPI) -> None:
    routes = {
        (method, path) for path, methods in app.openapi()["paths"].items() for method in methods
    }
    assert routes == PUBLIC | HEALTH | set(ROUTES)


@pytest.mark.parametrize("caller", CALLERS)
@pytest.mark.parametrize("route", ROUTES)
def test_every_route_with_every_caller(
    app: FastAPI,
    client: TestClient,
    users: dict[Role, UUID],
    owner_engine: Engine,
    use_key: Callable[..., ClientApp],
    route: tuple[str, str],
    caller: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    access = ROUTES[route]
    monkeypatch.setattr(runs, "is_up_to_date", lambda *_: True)  # the result here is made up
    headers = {}
    expected = None  # the refusal's status and code, or None if the caller is let in
    if caller == "nobody":
        expected = (401, "not_logged_in")
    elif caller in set(Role):
        log_in(client, caller)
        headers = csrf(client)
        if caller not in access.roles:
            expected = (403, "forbidden")
    else:
        with owner_engine.connect() as conn:
            org_id = conn.scalars(text("SELECT id FROM orgs")).one()
        has_scopes = caller == "app with all scopes"
        use_key(org_id, scopes=CLIENT_APP_PERMISSIONS if has_scopes else ())
        headers = as_app()
        if not access.apps:
            expected = (403, "human_required")
        elif not has_scopes:
            expected = (403, "forbidden")

    path = route[1].format(
        document_id=add_failed_document(owner_engine, access.new_vendor, access.type_known),
        page_no=1,
        policy_id=add_policy(owner_engine),
        vendor_id=VENDOR_ID,
        contact_id=CONTACT_ID,
        email_id=EMAIL_ID,
        question_id=QUESTION_ID,
        conversation_id=QUESTION_ID,
    )
    if "/questions/" in path and caller in set(Role):
        add_question(owner_engine, users[Role(caller)])
    if access.email:
        add_email(owner_engine, access.email)
        app.state.allowed_recipients = {EMAIL_TO}
    fake = FakeGoogle()
    app.state.google = fake.google
    add_google(owner_engine, fake)
    if access.sync:
        add_hold(owner_engine, access.sync)
    form: dict[str, Any] = {"json": access.body} if access.body else {}
    if access.form:
        form = {"files": {"file": ("x.pdf", make_pdf())}, "data": {"doc_type": "invoice"}}
    response = client.request(
        route[0].upper(), path, headers=headers, follow_redirects=False, **form
    )
    if expected:
        assert (response.status_code, response.json()["error"]["code"]) == expected
    else:
        assert 200 <= response.status_code < 400


@pytest.mark.parametrize(
    "header", ["Bearer made-up-key", "Bearer", "Basic YWRtaW46eA==", "letmein", ""]
)
@pytest.mark.parametrize("route", ROUTES)
def test_an_authorization_header_never_falls_back_to_the_cookie(
    client: TestClient, route: tuple[str, str], header: str
) -> None:
    log_in(client, "admin")
    response = client.request(
        route[0].upper(), route[1], headers={**csrf(client), "Authorization": header}
    )
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "invalid_api_key"
    assert client.get("/api/v1/auth/me").status_code == 200  # the login itself is untouched


def test_clerk_on_a_manager_action_is_403(app: FastAPI) -> None:
    @app.post("/decide", dependencies=[Depends(require(Permission.DECIDE_HELD))])
    def decide() -> dict[str, bool]:
        return {"decided": True}

    for role, expected in ((CLERK, 403), (MANAGER, 200), (ADMIN, 403)):
        with TestClient(app) as client:
            log_in(client, role.value)
            response = client.post("/decide", headers=csrf(client))
            assert response.status_code == expected
            if expected == 403:
                assert response.json()["error"]["code"] == "forbidden"


def test_users_list_shows_no_password_data(client: TestClient) -> None:
    log_in(client, "admin")
    response = client.get("/api/v1/users")
    assert [u["username"] for u in response.json()] == ["admin", "clerk", "manager"]
    assert "argon2" not in response.text
    assert set(response.json()[0]) == {"id", "username", "display_name", "role", "is_active"}
