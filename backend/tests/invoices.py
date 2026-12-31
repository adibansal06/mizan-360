"""Made-up invoices, saved straight into the database, to test who acts next. Fast enough for
thousands, because nothing is read and no rule runs. See tests/reading.py for real results."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Engine, Table, insert, select
from sqlalchemy.orm import Session

from mizan.metrics import Step, StoppedBy
from mizan.models import (
    Approval,
    Case,
    Discrepancy,
    Document,
    EmailMessage,
    ExtractionRun,
    Invoice,
    LlmCall,
    ReconciliationRun,
    RuleConfigVersion,
    SheetSyncRecord,
    TrackerConnection,
    User,
    Vendor,
    VendorContact,
)
from mizan.policy_config import DEFAULT_POLICY
from mizan.reconciliation.engine import ReconInput

NOON = datetime(2026, 12, 1, 6, 30, tzinfo=UTC)

# (outcome, rule, code), as the engine writes them.
VALUE = ("NEEDS_REVIEW", "TRUST_GATE", None)
VENDOR = ("NEEDS_REVIEW", None, "vendor_unconfirmed")
PRICE = ("MISMATCH", "PRICE_VARIANCE", None)
QUANTITY = ("MISMATCH", "QTY_VS_RECEIVED", None)
NO_RECEIPT = ("INCOMPLETE", None, "awaiting_receipt")
NO_ORDER = ("HOLD", None, "awaiting_classification")
COPY = ("HOLD", "DUPLICATE_HARD", "duplicate")
MAYBE_COPY = ("NEEDS_REVIEW", "DUPLICATE_SOFT", "possible_duplicate")
GST = ("NEEDS_REVIEW", "GST_RATE", "tax_rate_mismatch")
SUMS = ("MISMATCH", "TOTALS", None)
CHARGE = ("NEEDS_REVIEW", "EXTRA_CHARGE", None)
UNIT = ("NEEDS_REVIEW", "UNIT", None)
BUYER = ("NEEDS_REVIEW", "BUYER", "another_buyer")
OTHER = {"document_id": str(uuid4()), "number": "INV-0", "date": None, "amount": None}
WORST = ("HOLD", "MISMATCH", "INCOMPLETE", "NEEDS_REVIEW")


# Each needs the ones before it.
IN_ORDER: tuple[Any, ...] = (
    Document, LlmCall, ExtractionRun, Invoice, ReconciliationRun, Discrepancy, Case, Approval,
    SheetSyncRecord, EmailMessage,
)  # fmt: skip


@dataclass
class Made:
    """One invoice. Without `reasons` it matches."""

    reasons: Sequence[tuple[str, str | None, str | None]] = ()
    outcome: str | None = None  # else the worst of the reasons
    checked: bool = True
    status: str = "extracted"
    detected_type: str | None = None
    decisions: Sequence[str] = ()
    email: str | None = None  # its state
    case: str | None = "open"
    total: str | None = "100.00"
    currency: str | None = "INR"
    unsure: Sequence[str] = ()
    vendor: UUID | None = None
    vendor_name: str | None = "Printed Ltd."
    number: str | None = None
    order: str | None = "PO-1"
    at: datetime = NOON
    printed: date | None = None  # the date on the invoice
    decided_at: datetime = NOON  # the first decision. Each other one is a minute later
    sentence: str = "x"  # of every reason
    sheet: str | None = None  # how far the last decision is
    doc_type: str = "invoice"
    more: dict[str, Any] = field(default_factory=dict)


# One of every step, several in more than one way. The expected step and its problems.
EXAMPLES: dict[str, tuple[Made, Step, set[StoppedBy]]] = {
    "decided": (Made([PRICE], decisions=["hold", "reject"]), Step.DECIDED, set()),
    "cleared": (Made(decisions=["cleared"]), Step.DECIDED, set()),
    "decided, and its document failed later": (
        Made([PRICE], decisions=["reject"], status="failed"), Step.DECIDED, set()),
    "unread": (Made(checked=False, status="failed"), Step.UNREAD, set()),
    "uploaded": (Made(checked=False, status="uploaded"), Step.READING, set()),
    "processing": (Made(checked=False, status="processing"), Step.READING, set()),
    "read, not compared": (Made(checked=False), Step.READING, set()),
    "type in question": (
        Made(checked=False, detected_type="purchase_order"), Step.CHECK_VALUES,
        {StoppedBy.DOCUMENT_TYPE}),
    "on hold": (Made([PRICE, VALUE], decisions=["hold"]), Step.ON_HOLD,
                {StoppedBy.PRICE, StoppedBy.VALUE}),
    "on hold, but matches now": (Made(decisions=["hold"]), Step.ON_HOLD, set()),
    "on hold and an email": (Made([PRICE], decisions=["hold"], email="sent"), Step.ON_HOLD,
                             {StoppedBy.PRICE}),
    "supplier": (Made([PRICE, VALUE], email="sent"), Step.SUPPLIER,
                 {StoppedBy.PRICE, StoppedBy.VALUE}),
    "the goods came after the email": (Made(email="sent"), Step.CLEAR, set()),
    "case closed after the email": (Made([PRICE], email="sent", case="closed"), Step.DECIDE,
                                    {StoppedBy.PRICE}),
    "email queued": (Made([QUANTITY], email="queued"), Step.DECIDE,
                     {StoppedBy.BILLED_ABOVE_ACCEPTED}),
    "email sending": (Made([PRICE], email="sending"), Step.DECIDE, {StoppedBy.PRICE}),
    "email unknown": (Made([PRICE], email="unknown"), Step.DECIDE, {StoppedBy.PRICE}),
    "email failed": (Made([PRICE], email="failed"), Step.DECIDE, {StoppedBy.PRICE}),
    "a confirmed copy": (Made([COPY, VALUE, VENDOR]), Step.DECIDE,
                         {StoppedBy.DUPLICATE, StoppedBy.VALUE, StoppedBy.NEW_VENDOR}),
    "a value": (Made([PRICE, VALUE, VENDOR]), Step.CHECK_VALUES,
                {StoppedBy.PRICE, StoppedBy.VALUE, StoppedBy.NEW_VENDOR}),
    "a value twice": (Made([VALUE, VALUE]), Step.CHECK_VALUES, {StoppedBy.VALUE}),
    "value needed": (Made([("NEEDS_REVIEW", "TOTALS", "value_needed")]), Step.CHECK_VALUES,
                     {StoppedBy.VALUE}),
    "receipt unclear": (Made([("NEEDS_REVIEW", None, "receipt_unclear")]), Step.CHECK_VALUES,
                        {StoppedBy.VALUE}),
    "earlier unclear": (Made([("NEEDS_REVIEW", None, "earlier_invoice_unclear")]),
                        Step.CHECK_VALUES, {StoppedBy.VALUE}),
    "goods or service": (Made([("NEEDS_REVIEW", None, "goods_or_service_unknown")]),
                         Step.CHECK_VALUES, {StoppedBy.VALUE}),
    "vendor of the order": (
        Made([("NEEDS_REVIEW", "VENDOR_CONSISTENCY", "vendor_unknown")]), Step.CHECK_VALUES,
        {StoppedBy.VALUE}),
    "no order and a value": (Made([NO_ORDER, VALUE]), Step.CHECK_VALUES,
                             {StoppedBy.NO_ORDER, StoppedBy.VALUE}),
    "a new vendor": (Made([PRICE, VENDOR]), Step.CONFIRM_VENDOR,
                     {StoppedBy.PRICE, StoppedBy.NEW_VENDOR}),
    "no order": (Made([NO_ORDER]), Step.MISSING_DOCUMENT, {StoppedBy.NO_ORDER}),
    "no receipt": (Made([NO_RECEIPT, GST]), Step.MISSING_DOCUMENT,
                   {StoppedBy.NO_RECEIPT, StoppedBy.GST_RATE}),
    "matches": (Made(), Step.CLEAR, set()),
    "matches within the limits": (
        Made([("MATCHED_WITHIN_TOLERANCE", "PRICE_VARIANCE", None)],
             outcome="MATCHED_WITHIN_TOLERANCE"), Step.CLEAR, set()),
    "price": (Made([PRICE, NO_RECEIPT], outcome="MISMATCH"), Step.DECIDE,
              {StoppedBy.PRICE, StoppedBy.NO_RECEIPT}),
    "many": (Made([QUANTITY, SUMS, MAYBE_COPY, GST, CHARGE, UNIT, BUYER]), Step.DECIDE,
             {StoppedBy.BILLED_ABOVE_ACCEPTED, StoppedBy.SUMS, StoppedBy.DUPLICATE,
              StoppedBy.GST_RATE, StoppedBy.EXTRA_CHARGE, StoppedBy.LINE, StoppedBy.OTHER}),
}  # fmt: skip


def table(model: Any) -> Table:
    found: Table = model.__table__
    return found


def add_tracker(db: Session, org: UUID, person: UUID) -> UUID:
    tracker = TrackerConnection(
        org_id=org, spreadsheet_id="x", spreadsheet_name="x", sheet_id=1, sheet_title="x",
        column_map={}, header_fingerprint="x", prepared_by=person,
    )  # fmt: skip
    db.add(tracker)
    db.flush()
    return tracker.id


def add_vendor(engine: Engine, org: UUID, name: str | None) -> UUID:
    with Session(engine) as db, db.begin():
        vendor = Vendor(org_id=org, name=name)
        db.add(vendor)
        db.flush()
        return vendor.id


def _snapshot(invoice: UUID, one: Made) -> dict[str, Any]:
    """Enough to open the invoice's page. It has no lines, and its order isn't found.
    The reasons have no values, so the page's email card can't be loaded for some of them."""
    return ReconInput(
        invoice_id=invoice, number=one.number, po_reference=one.order, currency=one.currency,
        lines=[], vendor_confirmed=True, orders_found=0, order=None, receipts=[], earlier=[],
        unsure=list(one.unsure), document_date=one.printed,
    ).model_dump(mode="json")  # fmt: skip


def add_invoices(engine: Engine, org: UUID, made: Sequence[Made]) -> list[str]:
    """Their documents' ids. `engine` is the owner's, and `org` has at least one person."""
    rows: dict[Any, list[dict[str, Any]]] = {}

    def add(model: Any, /, **values: Any) -> UUID:
        key = uuid4()
        rows.setdefault(model, []).append({"id": key, "org_id": org, **values})
        return key

    with Session(engine) as db, db.begin():
        person = db.scalars(select(User.id).where(User.org_id == org)).first()
        assert person is not None
        policy = db.scalar(select(RuleConfigVersion.id).where(RuleConfigVersion.org_id == org))
        if policy is None:
            policy = uuid4()
            db.add(RuleConfigVersion(id=policy, org_id=org, version=1, params=DEFAULT_POLICY,
                                     is_system_default=True))  # fmt: skip
        tracker = db.scalar(select(TrackerConnection.id).where(TrackerConnection.org_id == org))
        if tracker is None and any(one.sheet for one in made):
            tracker = add_tracker(db, org, person)
        writer = uuid4()
        db.add(Vendor(id=writer, org_id=org, name="Only for the emails"))
        db.flush()
        contact = VendorContact(org_id=org, vendor_id=writer, email="x@y.example", added_by=person)
        db.add(contact)
        db.flush()

        ids = []
        for one in made:
            linked = {"vendor_id": one.vendor, "vendor_linked_via": "gstin" if one.vendor else None,
                      "vendor_linked_at": NOON if one.vendor else None}  # fmt: skip
            document = add(
                Document, doc_type=one.doc_type, status=one.status, sha256=uuid4().hex,
                failure_reason="schema" if one.status == "failed" else None, file_name="x.pdf",
                byte_size=1, page_count=1, detected_type=one.detected_type, created_at=one.at,
                document_number=one.number, vendor_name=one.vendor_name, **linked, **one.more,
            )  # fmt: skip
            ids.append(str(document))
            if not one.checked or one.doc_type != "invoice":
                continue
            call = add(
                LlmCall, purpose="x", provider="x", model="x", prompt_version="x", status="ok",
                cost_usd=0, is_worst_case=False, price_version="x",
            )  # fmt: skip
            read = add(
                ExtractionRun, document_id=document, llm_call_id=call, doc_type="invoice",
                model="x", prompt_version="x", input_hash="x", stop_reason="x", answer="x",
                problems=["x"],
            )  # fmt: skip
            invoice = add(
                Invoice, document_id=document, run_id=read, document_number=one.number,
                grand_total=one.total and Decimal(one.total), currency=one.currency,
                po_reference=one.order, document_date=one.printed,
            )  # fmt: skip
            worst = min((WORST.index(r[0]) for r in one.reasons if r[0] in WORST), default=None)
            outcome = one.outcome or ("MATCHED" if worst is None else WORST[worst])
            for run_no in (1, 2):  # the first was another result, which must not count
                result = "HOLD" if run_no == 1 else outcome
                run = add(
                    ReconciliationRun, invoice_id=invoice, run_no=run_no, rule_config_id=policy,
                    outcome=result, snapshot=_snapshot(invoice, one), snapshot_hash="x",
                    engine_version="1", limits={}, not_checked=[],
                )  # fmt: skip
                reasons = [NO_ORDER] if run_no == 1 else one.reasons
                for position, (each, rule, code) in enumerate(reasons, start=1):
                    add(
                        Discrepancy, run_id=run, position=position, outcome=each, rule_id=rule,
                        code=code, rule_version="1", limits={}, sentence=one.sentence,
                        values=OTHER if rule in ("DUPLICATE_HARD", "DUPLICATE_SOFT") else {},
                    )  # fmt: skip
            case = add(
                Case, invoice_id=invoice, status=one.case,
                closed_because=[] if one.case == "closed" else None,
            )  # fmt: skip
            for step, decision in enumerate(one.decisions):
                pays = decision == "cleared"
                last = add(
                    Approval, case_id=case, invoice_id=invoice, run_id=run, outcome=outcome,
                    decision=decision, reason=None if pays else "x", decided_by=person,
                    invoice_total=Decimal("100") if pays else None,
                    approved_amount=Decimal("100") if pays else None,
                    created_at=one.decided_at + timedelta(minutes=step),
                )  # fmt: skip
                if one.sheet:
                    is_last = step == len(one.decisions) - 1
                    add(
                        SheetSyncRecord, connection_id=tracker, case_id=case, decision_id=last,
                        status=one.sheet if is_last else "conflict",
                    )  # fmt: skip
            if one.email:
                on_its_way = one.email in ("sending", "sent", "unknown")
                add(
                    EmailMessage, invoice_id=invoice, run_id=run, contact_id=contact.id,
                    reference=uuid4().hex, request="explain", state=one.email, about={},
                    subject="x", text="x", recipient="x@y.example", body="x", sha256="x",
                    created_by=person, confirmed_by=person, confirmed_at=NOON,
                    sent_by=person if on_its_way else None,
                    sending_at=NOON if on_its_way else None,
                    sent_at=NOON if one.email == "sent" else None,
                )  # fmt: skip
        for model in IN_ORDER:
            if model in rows:
                db.execute(insert(table(model)), rows[model])
        return ids
