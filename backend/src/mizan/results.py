"""The result of matching an invoice, and what a person decides about it."""

from collections.abc import Mapping
from datetime import date as date_
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from mizan import audit, records, vendors
from mizan.auth import CurrentUser, Principal, require
from mizan.db import Db
from mizan.documents import (
    UPLOAD_PATH,
    DocumentType,
    LineKind,
    Outcome,
    can_read,
    find_document,
    names_of,
)
from mizan.errors import ApiError, error_responses
from mizan.extraction.fields import SPECS, critical_cells
from mizan.models import (
    Approval,
    Case,
    Document,
    Invoice,
    InvoiceLine,
    ReconciliationRun,
    RuleConfigVersion,
    User,
)
from mizan.policy import Permission
from mizan.reconciliation import runs

router = APIRouter(prefix=UPLOAD_PATH, tags=["results"])


class Mode(StrEnum):
    THREE_WAY = "three_way"
    TWO_WAY = "two_way"


class SourceOut(BaseModel):
    document_id: UUID
    number: str | None


class OtherInvoiceOut(BaseModel):
    document_id: UUID
    number: str | None
    date: date_ | None
    amount: Decimal | None


class ReasonOut(BaseModel):
    outcome: Outcome
    rule: str | None = Field(description="A rule of the policy, such as `PRICE_VARIANCE`.")
    code: str | None = Field(
        description="A situation without a rule of its own, such as `awaiting_receipt`."
    )
    line: int | None = Field(description="The invoice's line. Null: the whole invoice.")
    sentence: str = Field(description="The reason in words, written by code, never by the AI.")
    difference: Decimal | None
    limits: dict[str, str] = Field(description="The limits of the policy that were applied.")
    other_invoice: OtherInvoiceOut | None = Field(
        description="The invoice that this one duplicates, or may duplicate."
    )


class LineResultOut(BaseModel):
    line: int
    item_code: str | None
    description: str | None
    unit: str | None
    po_line: str | None = Field(description="The line of the order it was compared with.")
    mode: Mode | None
    outcome: Outcome | None = Field(description="Null if there was no order to compare with.")
    ordered: Decimal | None
    accepted: Decimal | None = Field(description="Over all receipts. Null for a service.")
    invoiced: Decimal | None = Field(description="On this line of this invoice.")
    invoiced_before: Decimal | None = Field(description="On earlier invoices for this order.")
    order_price: Decimal | None
    invoice_price: Decimal | None
    receipts: list[SourceOut]


class RunOut(BaseModel):
    id: UUID = Field(description="Send this with a decision.")
    run_no: int
    outcome: Outcome = Field(
        description="The worst of its reasons. `MATCHED` means ready to clear, never approved."
    )
    policy_version: int
    limits: dict[str, str] = Field(description="Every limit of that policy version.")
    not_checked: list[str] = Field(description="Rules of the policy that did not run.")
    currency: str | None
    order: SourceOut | None
    reasons: list[ReasonOut] = Field(description="All of them, worst first.")
    lines: list[LineResultOut]
    created_at: datetime


class CaseStatus(StrEnum):
    OPEN = "open"
    CLOSED = "closed"
    DECIDED = "decided"


class CaseOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    status: CaseStatus = Field(
        description="`closed`: by itself, because the invoice matches now. Nobody has cleared or"
        " approved it. It opens again if a later result doesn't match."
    )
    closed_because: list[str] | None = Field(
        description="Only when `closed`: the codes of the reasons it was open for."
    )
    created_at: datetime
    updated_at: datetime


class Decision(StrEnum):
    CLEARED = "cleared"
    APPROVE_AS_INVOICED = "approve_as_invoiced"
    APPROVE_WITH_ADJUSTMENT = "approve_with_adjustment"
    HOLD = "hold"
    REJECT = "reject"


class DecisionOut(BaseModel):
    id: UUID
    decision: Decision
    reason: str | None = Field(description="Null only if it was cleared, or for an adjustment.")
    run_id: UUID = Field(description="The result it was based on.")
    decided_by: str
    created_at: datetime


class Mark(StrEnum):
    CHANGED = "changed"
    NOT_PRINTED = "not_printed"
    NOT_ON_PAGE = "not_on_page"
    MADE_A_SERVICE = "made_a_service"


class ByPersonOut(BaseModel):
    """A value that this result uses and that rests on a person's word. It blocks nothing, but look
    at it before deciding."""

    document_id: UUID
    document_type: DocumentType
    document_number: str | None
    kind: LineKind | None
    line: int | None = Field(description="The row on that document. Null: not in a table.")
    name: str
    marks: list[Mark] = Field(
        description="All that are true. `changed`: another value counts than the one that was read."
        " `not_printed`: a person said that it isn't on the document."
        " `not_on_page`: given or confirmed by a person, and not found in the text of the document."
        " `made_a_service`: a person said that this line of the order is a service, so no goods"
        " receipt is needed."
    )
    raw_text: str | None = Field(description="Exactly as read from the page. Null: nothing.")
    read_value: str | None = Field(
        description="What was understood from it. Null: nothing certain."
    )
    value: str | None = Field(description="What counts now. Null: not printed, says a person.")
    by: str = Field(description="Who gave the value, or confirmed it if nobody changed it.")
    reason: str | None


class ResultOut(BaseModel):
    run: RunOut | None = Field(description="The newest result. Null until the first check.")
    case: CaseOut | None = Field(description="Opened when an invoice doesn't match.")
    decisions: list[DecisionOut] = Field(description="Oldest first.")
    by_people: list[ByPersonOut] = Field(
        description="On the invoice, its order, its receipts and earlier invoices."
    )


Decider = Annotated[Principal, Depends(require(Permission.DECIDE_HELD))]


def _invoice(db: Session, document_id: UUID) -> Invoice | None:
    """Null for an invoice that wasn't read yet, or whose type is in question."""
    document = find_document(db, document_id)
    if document.doc_type != "invoice":
        raise ApiError(404, "not_an_invoice", "Only an invoice has a result")
    return db.scalar(select(Invoice).where(Invoice.document_id == document.id))


@router.get(
    "/{document_id}/result",
    summary="Get the result of matching an invoice",
    dependencies=[can_read],
    responses=error_responses(401, 403, 404, 422),
)
def get_result(db: Db, document_id: UUID) -> ResultOut:
    """How the invoice compares with its order and receipts, and why. Amounts and quantities are
    strings, never JSON numbers. 404 `not_an_invoice` for other documents.
    """
    invoice = _invoice(db, document_id)
    if invoice is None:
        return ResultOut(run=None, case=None, decisions=[], by_people=[])
    run = runs.current(db, invoice.id)
    case = db.scalar(select(Case).where(Case.invoice_id == invoice.id))
    decisions = db.execute(
        select(Approval, User.display_name)
        .join(User, User.id == Approval.decided_by)
        .where(Approval.invoice_id == invoice.id)
        .order_by(Approval.created_at, Approval.id)
    )
    return ResultOut(
        run=_run(db, run) if run else None,
        case=CaseOut.model_validate(case) if case else None,
        decisions=[_decision(row, name) for row, name in decisions],
        by_people=_by_people(db, invoice),
    )


# Not critical, but a wrong one compares the wrong lines, skips the receipt, or decides whether the
# supplier's GSTIN can be used (mizan.vendors.printed_on).
_CHANGES_THE_RESULT = frozenset({"item_code", "goods_or_service", "buyer_gstin"})


def _marks(kind: str, name: str, value: records.Current, is_critical: bool) -> list[Mark]:
    """None: it doesn't rest on a person, or it can't change the result."""
    if value.correction is None:
        return []
    is_changed = records.is_changed(kind, value)
    is_absent = value.value is None  # says a person, and that is enough for the trust gate
    marks = []
    if value.correction.found_on_page is False:
        marks.append(Mark.NOT_ON_PAGE)
    if name == "goods_or_service" and value.value == "service":
        marks.append(Mark.MADE_A_SERVICE)
    matters = is_critical or name in _CHANGES_THE_RESULT
    if not (marks or (is_changed and matters) or (is_absent and is_critical)):
        return []
    first = [Mark.CHANGED] if is_changed else []
    return [*first, *([Mark.NOT_PRINTED] if is_absent else []), *marks]


def _by_people(db: Session, invoice: Invoice) -> list[ByPersonOut]:
    """On the invoice, its order, its receipts and earlier invoices. One entry for each value."""
    found: list[tuple[ByPersonOut, UUID]] = []

    def look(
        record: records.Record, doc_type: str, row: records.CurrentRow | None,
        values: Mapping[str, records.Current], kinds: Mapping[str, str], critical: frozenset[str],
    ) -> None:  # fmt: skip
        for name, value in values.items():
            marks = _marks(kinds[name], name, value, name in critical)
            made = value.change or value.correction
            if not marks or made is None:
                continue
            entry = ByPersonOut(
                document_id=record.document_id, document_type=DocumentType(doc_type),
                document_number=record.document_number, kind=LineKind(row.kind) if row else None,
                line=row.position if row else None, name=name, marks=marks,
                raw_text=value.raw_text, read_value=value.read_value, value=value.value,
                by="", reason=made.reason,
            )  # fmt: skip
            found.append((entry, made.corrected_by))

    for record in runs.used_by(db, invoice):
        values = records.values_of(db, record.run_id)
        doc_type, spec = values.doc_type, SPECS[values.doc_type]
        critical = records.critical_fields(values)
        look(record, doc_type, None, values.header, spec.header, critical)
        for row in values.rows:
            cells = critical_cells(doc_type, row.kind)
            look(record, doc_type, row, row.cells, spec.line, cells)
    people = names_of(db, [person for _, person in found])
    return [entry.model_copy(update={"by": people[person]}) for entry, person in found]


def _run(db: Session, run: ReconciliationRun) -> RunOut:
    order = run.snapshot["order"]
    printed = {
        row.id: row
        for row in db.scalars(select(InvoiceLine).where(InvoiceLine.invoice_id == run.invoice_id))
    }
    return RunOut(
        id=run.id,
        run_no=run.run_no,
        outcome=Outcome(run.outcome),
        policy_version=db.scalars(
            select(RuleConfigVersion.version).where(RuleConfigVersion.id == run.rule_config_id)
        ).one(),
        limits=run.limits,
        not_checked=run.not_checked,
        currency=run.snapshot["currency"],
        order=SourceOut(document_id=order["document_id"], number=order["number"])
        if order
        else None,
        reasons=[
            ReasonOut(
                outcome=Outcome(row.outcome), rule=row.rule_id, code=row.code, line=row.line,
                sentence=row.sentence, difference=row.difference, limits=row.limits,
                other_invoice=OtherInvoiceOut.model_validate(row.values)
                if row.rule_id in ("DUPLICATE_HARD", "DUPLICATE_SOFT") else None,
            )
            for row in runs.reasons_of(db, run.id)
        ],
        lines=[
            LineResultOut(
                line=row.line,
                item_code=printed[row.invoice_line_id].item_code,
                description=printed[row.invoice_line_id].description,
                unit=printed[row.invoice_line_id].unit,
                po_line=row.po_line,
                mode=Mode(row.mode) if row.mode else None,
                outcome=Outcome(row.outcome) if row.outcome else None,
                ordered=row.ordered,
                accepted=row.accepted,
                invoiced=row.invoiced,
                invoiced_before=row.invoiced_before,
                order_price=row.order_price,
                invoice_price=row.invoice_price,
                receipts=[SourceOut(**source) for source in row.receipts],
            )
            for row in runs.lines_of(db, run.id)
        ],
        created_at=run.created_at,
    )  # fmt: skip


def _decision(row: Approval, decided_by: str) -> DecisionOut:
    return DecisionOut(
        id=row.id, decision=Decision(row.decision), reason=row.reason, run_id=row.run_id,
        decided_by=decided_by, created_at=row.created_at,
    )  # fmt: skip


def _waiting() -> ApiError:
    return ApiError(
        409, "check_waiting",
        "Something on this order has changed, and the invoice is being checked again. Wait for the"
        " new result",
    )  # fmt: skip


def _case_for(db: Session, invoice: Invoice, decision: Decision) -> Case:
    """An invoice that matches may have no case, or a closed one. A decision always has one."""
    case = db.scalar(select(Case).where(Case.invoice_id == invoice.id))
    if case is None:
        case = Case(invoice_id=invoice.id)
        db.add(case)
    is_open = decision is Decision.HOLD
    case.status = (CaseStatus.OPEN if is_open else CaseStatus.DECIDED).value
    case.closed_because, case.updated_at = None, func.now()
    db.flush()
    return case


class DecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: UUID = Field(description="The result you are looking at: `run.id`.")
    decision: Literal[Decision.HOLD, Decision.REJECT]
    reason: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=1000, pattern=r"^[^\x00]*$"
        ),
    ]


@router.post(
    "/{document_id}/decisions",
    status_code=201,
    summary="Hold or reject an invoice",
    responses=error_responses(401, 403, 404, 409, 422),
)
def decide(
    db: Db, principal: Decider, user: CurrentUser, document_id: UUID, body: DecisionIn
) -> DecisionOut:
    """Only a logged-in Finance Manager. After a hold the case stays open, and the invoice is still
    checked again when a document arrives. A reject is final, and the invoice no longer counts
    towards its order.

    409: `newer_result` (look again first) · `check_waiting` (a document of this order has
    changed, and the new result isn't there yet) · `check_failed` (that check failed: `POST
    /documents/{id}/retry` tries it again) · `already_rejected` · `already_on_hold` (on this same
    result) · `already_decided` · `not_checked_yet`.
    """
    find_document(db, document_id)
    # While we have this, nobody else decides, corrects, links or checks an invoice of this client.
    vendors.lock(db, principal.org_id)
    invoice = _invoice(db, document_id)
    run = runs.current(db, invoice.id) if invoice else None
    if invoice is None or run is None:
        raise ApiError(409, "not_checked_yet", "This invoice hasn't been checked yet")
    last = db.scalar(
        select(Approval)
        .where(Approval.invoice_id == invoice.id)
        .order_by(Approval.created_at.desc(), Approval.id.desc())
        .limit(1)
    )
    if last and last.decision == Decision.REJECT:
        raise ApiError(409, "already_rejected", "This invoice has already been rejected")
    if last and last.decision != Decision.HOLD:
        raise ApiError(409, "already_decided", "This invoice has already been cleared or approved")
    if run.id != body.run_id:
        raise ApiError(409, "newer_result", "This invoice was checked again. Look at the result")
    check = runs.last_check(db, db.get_one(Document, document_id))
    if check and check.status == "failed":
        raise ApiError(
            409, "check_failed",
            "This invoice may be out of date, because its last check failed. Try again first",
        )  # fmt: skip
    if check and check.status != "done":
        raise _waiting()
    if last and last.run_id == run.id and body.decision is Decision.HOLD:
        raise ApiError(409, "already_on_hold", "This invoice is already on hold")
    if not runs.is_up_to_date(db, invoice, run):
        vendors.check_documents(db, principal.org_id, {document_id})
        db.commit()
        raise _waiting()

    case = _case_for(db, invoice, body.decision)
    decision = Approval(
        case_id=case.id, invoice_id=invoice.id, run_id=run.id, outcome=run.outcome,
        decision=body.decision.value,
        reason=body.reason, decided_by=user.id,
    )  # fmt: skip
    db.add(decision)
    db.flush()
    if body.decision is not Decision.HOLD:
        runs.after_final_decision(db, invoice, decision.id)
    audit.record(
        db,
        f"invoice.{body.decision.value}",
        entity_type="invoice",
        entity_id=invoice.id,
        org_id=principal.org_id,
        actor=user,
        after={"run_id": str(run.id), "outcome": run.outcome},
    )
    db.flush()
    result = _decision(decision, user.display_name)
    db.commit()
    return result
