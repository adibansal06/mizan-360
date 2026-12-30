"""The result of matching an invoice, and what a person decides about it."""

from collections.abc import Mapping
from datetime import date as date_
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from mizan import audit, metrics, records, sync, tracker, vendors
from mizan.auth import CurrentUser, Principal, require
from mizan.db import Db
from mizan.decisions import PAYS, Decision, last_of, problems_of, proposed_difference, refusals
from mizan.documents import (
    UPLOAD_PATH,
    DocumentType,
    LineKind,
    Outcome,
    find_document,
    names_of,
)
from mizan.errors import ApiError, FieldProblem, error_responses
from mizan.extraction.fields import SPECS, critical_cells
from mizan.metrics import Acts, NextStep, Step
from mizan.models import (
    Approval,
    Case,
    Document,
    Invoice,
    InvoiceLine,
    ReconciliationRun,
    RuleConfigVersion,
    SheetSyncRecord,
    TrackerConnection,
    User,
)
from mizan.policy import Permission
from mizan.reconciliation import runs
from mizan.sync import Choice, SyncStatus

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
        description="Only when `closed`: the codes of the reasons it was open for. Empty: it never"
        " was open."
    )
    created_at: datetime
    updated_at: datetime
    waiting_for_supplier_since: datetime | None = Field(
        default=None,
        description="An email about this invoice went to the supplier then, the last one, and the"
        " case is still open and the newest result doesn't match.",
    )


class ReasonCode(StrEnum):
    """Why another amount than the invoice's is approved."""

    QTY_SHORT_RECEIVED = "qty_short_received"
    PRICE_ABOVE_PO = "price_above_po"
    AWAITING_CREDIT_NOTE = "awaiting_credit_note"
    OTHER = "other"


class DecisionOut(BaseModel):
    id: UUID
    decision: Decision
    reason: str | None = Field(description="Null only if it was cleared, or for an adjustment.")
    approved_amount: Decimal | None = Field(
        description="What may be paid. Null for a hold and a reject."
    )
    invoice_total: Decimal | None = Field(description="What the invoice asked for then.")
    reason_code: ReasonCode | None = Field(description="Only for an adjustment, as is `basis`.")
    basis: str | None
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


class RefusalOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    code: str
    why: str = Field(description="In plain words, with who can do it instead.")


class OptionOut(BaseModel):
    decision: Decision
    refusal: RefusalOut | None = Field(description="Null: you may do this.")


class SyncConflictOut(BaseModel):
    column: str
    in_tracker: str
    from_mizan: str


class SyncOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    status: SyncStatus = Field(
        description="`conflict`: a person has changed a cell of Mizan's · `row_missing`: a person"
        " has deleted the row · `paused`: the tracker's headers have changed. In these three, and"
        " in `failed` and `needs_reconnect`, nothing was written."
    )
    reason: str | None = Field(
        description="A fixed code. With `queued`: why the last attempt failed."
    )
    attempt: int = Field(description="Send it with a choice.")
    conflicts: list[SyncConflictOut] = Field(description="Only with `conflict`.")
    written_at: datetime | None


class NextStepOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    step: Step
    acts: Acts = Field(description="Who acts next: a role, never one person.")


class ResultOut(BaseModel):
    next_step: NextStepOut = Field(description="The same as in the list and on Home.")
    run: RunOut | None = Field(description="The newest result. Null until the first check.")
    case: CaseOut | None = Field(description="Opened when an invoice doesn't match.")
    decisions: list[DecisionOut] = Field(description="Oldest first.")
    by_people: list[ByPersonOut] = Field(
        description="On the invoice, its order, its receipts and earlier invoices."
    )
    options: list[OptionOut] = Field(
        description="What you may decide about this result now. Empty for a client app, before the"
        " first check and after a final decision."
    )
    proposed_difference: Decimal | None = Field(
        description="What was billed above the order's prices and the quantities received or"
        " ordered, before tax. PROPOSED, NOT A PAYABLE AMOUNT: only a person decides what is paid."
    )
    sync: SyncOut | None = Field(
        description="The last decision's way into the tracker, a Google Sheet. Null: there is no"
        " decision, or it wasn't sent. The decision counts either way."
    )


# The role alone doesn't say who may decide what: see mizan.decisions.
Decider = Annotated[Principal, Depends(require(Permission.CLEAR_MATCHED))]
Reader = Annotated[Principal, Depends(require(Permission.READ_RECORDS))]


def _invoice(db: Session, document_id: UUID) -> Invoice | None:
    """Null for an invoice that wasn't read yet, or whose type is in question."""
    document = find_document(db, document_id)
    if document.doc_type != "invoice":
        raise ApiError(404, "not_an_invoice", "Only an invoice has a result")
    return db.scalar(select(Invoice).where(Invoice.document_id == document.id))


@router.get(
    "/{document_id}/result",
    summary="Get the result of matching an invoice",
    responses=error_responses(401, 403, 404, 422),
)
def get_result(db: Db, principal: Reader, document_id: UUID) -> ResultOut:
    """How the invoice compares with its order and receipts, and why. Amounts and quantities are
    strings, never JSON numbers. 404 `not_an_invoice` for other documents.
    """
    invoice = _invoice(db, document_id)
    found = metrics.of(db, document_id)
    if found is None:  # it became another type a moment ago
        raise ApiError(404, "not_an_invoice", "Only an invoice has a result")
    next_step = NextStepOut.model_validate(found)
    if invoice is None:
        return ResultOut(
            next_step=next_step, run=None, case=None, decisions=[], by_people=[], options=[],
            proposed_difference=None, sync=None,
        )  # fmt: skip
    run = runs.current(db, invoice.id)
    case = db.scalar(select(Case).where(Case.invoice_id == invoice.id))
    decisions = db.execute(
        select(Approval, User.display_name)
        .join(User, User.id == Approval.decided_by)
        .where(Approval.invoice_id == invoice.id)
        .order_by(Approval.created_at, Approval.id)
    ).all()
    record = sync.of(db, decisions[-1][0].id) if decisions else None
    caller = principal.caller
    return ResultOut(
        next_step=next_step,
        run=_run(db, run) if run else None,
        case=_case(case, found) if case else None,
        decisions=[_decision(row, name) for row, name in decisions],
        by_people=_by_people(db, invoice),
        options=[
            OptionOut(
                decision=decision, refusal=RefusalOut.model_validate(refusal) if refusal else None
            )
            for decision, refusal in refusals(db, caller, invoice, run).items()
        ]
        if run and isinstance(caller, User)
        else [],
        proposed_difference=proposed_difference(db, run) if run else None,
        sync=_sync(record) if record else None,
    )


def _case(case: Case, next_step: NextStep) -> CaseOut:
    shown = CaseOut.model_validate(case)
    if shown.status is CaseStatus.OPEN:
        shown.waiting_for_supplier_since = next_step.waiting_since
    return shown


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
    matters = is_critical or name in records.CHANGES_THE_RESULT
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
        decided_by=decided_by, created_at=row.created_at, approved_amount=row.approved_amount,
        invoice_total=row.invoice_total, basis=row.basis,
        reason_code=ReasonCode(row.reason_code) if row.reason_code else None,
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


_Text = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=1000, pattern=r"^[^\x00]*$")
]


class DecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: UUID = Field(description="The result you are looking at: `run.id`.")
    decision: Decision
    reason: _Text | None = Field(
        default=None,
        description="Required to approve as invoiced, to hold and to reject. Optional otherwise.",
    )
    approved_amount: Annotated[
        str | None, StringConstraints(pattern=r"^[0-9]{1,15}(\.[0-9]{1,2})?$")
    ] = Field(
        default=None,
        description="Only for an adjustment, and as text: more than 0 and at most the invoice's"
        " grand total. Mizan never fills it in.",
    )
    reason_code: ReasonCode | None = Field(default=None, description="Only for an adjustment.")
    basis: _Text | None = Field(
        default=None, description="Only for an adjustment: what the amount is based on."
    )


@router.post(
    "/{document_id}/decisions",
    status_code=201,
    summary="Clear, approve, hold or reject an invoice",
    responses=error_responses(401, 403, 404, 409, 422),
)
def decide(
    db: Db, principal: Decider, user: CurrentUser, document_id: UUID, body: DecisionIn
) -> DecisionOut:
    """Only a logged-in person. An AP Executive clears an invoice that matches. A Finance Manager
    can also approve one that doesn't, and hold or reject any. After a hold the case stays open, and
    the invoice is still checked again when a document arrives. Everything else is final. A rejected
    invoice no longer counts towards its order; a cleared or approved one always does.

    `GET /documents/{id}/result` lists in `options` what you may do, with the same refusals. 403:
    `forbidden` · `corrected_by_you` · `changed_by_a_person` (a Finance Manager must clear it) ·
    `vendor_confirmed_by_you` (the first invoice of a new vendor) · `on_hold`.

    409: `newer_result` (look again first) · `check_waiting` (a document of this order has
    changed, and the new result isn't there yet) · `check_failed` (that check failed: `POST
    /documents/{id}/retry` tries it again) · `already_rejected` · `already_on_hold` (on this same
    result) · `already_decided` · `not_checked_yet` · `not_matched` · `already_matches` (clear it) ·
    `must_be_checked` (a critical field of the invoice is missing or not certain, or no line was
    read) · `must_be_solved` (a duplicate, or no order) · `vendor_unconfirmed` · `no_total`. 422
    `invalid_decision` names each field and its problem.
    """
    find_document(db, document_id)
    # While we have this, nobody else decides, corrects, links or checks an invoice of this client.
    vendors.lock(db, principal.org_id)
    invoice = _invoice(db, document_id)
    run = runs.current(db, invoice.id) if invoice else None
    if invoice is None or run is None:
        raise ApiError(409, "not_checked_yet", "This invoice hasn't been checked yet")
    last = last_of(db, invoice.id)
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
    if not runs.is_up_to_date(db, invoice, run):
        vendors.check_documents(db, principal.org_id, {document_id})
        db.commit()
        raise _waiting()

    if refusal := refusals(db, user, invoice, run)[body.decision]:
        raise ApiError(refusal.status, refusal.code, refusal.why)
    sent = body.model_dump(include={"reason", "approved_amount", "reason_code", "basis"})
    if problems := problems_of(body.decision, invoice, sent):
        details = [FieldProblem(field=field, problem=problem) for field, problem in problems]
        raise ApiError(422, "invalid_decision", "Nothing was saved. Look at the fields", None,
                       details)  # fmt: skip

    case = _case_for(db, invoice, body.decision)
    total = invoice.grand_total if body.decision in PAYS else None
    decision = Approval(
        case_id=case.id, invoice_id=invoice.id, run_id=run.id, outcome=run.outcome,
        decision=body.decision.value,
        reason=body.reason or None, invoice_total=total, reason_code=body.reason_code,
        approved_amount=Decimal(body.approved_amount) if body.approved_amount else total,
        basis=body.basis, decided_by=user.id,
    )  # fmt: skip
    db.add(decision)
    db.flush()
    if body.decision is not Decision.HOLD:
        runs.after_final_decision(db, invoice, decision.id)
    paid = {"approved_amount": str(decision.approved_amount)} if body.decision in PAYS else {}
    audit.record(
        db,
        f"invoice.{body.decision.value}",
        entity_type="invoice",
        entity_id=invoice.id,
        org_id=principal.org_id,
        actor=user,
        after={"run_id": str(run.id), "outcome": run.outcome, **paid},
    )
    sync.after_decision(db, principal.org_id, decision)  # a job, so nothing here waits for Google
    db.flush()
    result = _decision(decision, user.display_name)
    db.commit()
    return result


# ---- The decision's way into the tracker ----


def _sync(record: SheetSyncRecord) -> SyncOut:
    return SyncOut(
        status=SyncStatus(record.status), reason=record.reason, attempt=record.attempt,
        conflicts=[SyncConflictOut(**each) for each in record.conflicts or []],
        written_at=record.written_at,
    )  # fmt: skip


def _last_record(db: Session, document_id: UUID) -> tuple[Approval, SheetSyncRecord] | None:
    """Locked, so two clicks wait for each other."""
    invoice = _invoice(db, document_id)
    decision = last_of(db, invoice.id) if invoice else None
    record = sync.of(db, decision.id, lock=True) if decision else None
    return (decision, record) if decision and record else None


@router.post(
    "/{document_id}/sync/retry",
    status_code=202,
    summary="Try again to write the last decision to the tracker",
    responses=error_responses(401, 403, 404, 409, 422),
)
def retry_sync(db: Db, principal: Decider, user: CurrentUser, document_id: UUID) -> SyncOut:
    """Only a logged-in person. The decision itself doesn't change. 409 `nothing_to_retry`: it is
    waiting, written, or needs a choice."""
    found = _last_record(db, document_id)
    connection = tracker.in_use(db)
    if found is None or connection is None or found[1].status not in sync.CAN_RETRY:
        raise ApiError(409, "nothing_to_retry", "There is nothing to try again")
    return _again(db, principal, connection, found[0])


def _again(
    db: Session, principal: Principal, connection: TrackerConnection, decision: Approval,
    choice: Choice | None = None,
) -> SyncOut:  # fmt: skip
    done = _sync(sync.queue(db, principal.org_id, connection, decision, choice))
    db.commit()
    return done


class ResolveIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    choice: Choice = Field(
        description="For a `conflict`: `keep_tracker` leaves the changed cells as they are and"
        " writes the others, `use_mizan` writes them all. For a `row_missing`: `leave_out`, or"
        " `add_again` as a new row."
    )
    attempt: int = Field(ge=1, description="`sync.attempt` of the result you are looking at.")


@router.post(
    "/{document_id}/sync/resolve",
    status_code=202,
    summary="Choose between the tracker's value and Mizan's",
    responses=error_responses(401, 403, 404, 409, 422),
)
def resolve_sync(
    db: Db, principal: Decider, user: CurrentUser, document_id: UUID, body: ResolveIn
) -> SyncOut:
    """Only a logged-in person. It counts for the values that were shown: if a cell has changed
    again since, there is a new conflict. 409 `sync_changed`: look at the result again."""
    found = _last_record(db, document_id)
    connection = tracker.in_use(db)
    if (
        found is None
        or connection is None
        or found[1].attempt != body.attempt
        or body.choice not in sync.CHOICES.get(SyncStatus(found[1].status), ())
    ):
        raise ApiError(409, "sync_changed", "This has changed in the meantime. Look at it again")
    decision, record = found
    columns = [each["column"] for each in record.conflicts or []]
    audit.record(
        db, "tracker.conflict_resolved", entity_type="invoice", entity_id=decision.invoice_id,
        org_id=principal.org_id, actor=user,
        after={"choice": body.choice.value, "columns": columns, "decision_id": str(decision.id)},
    )  # fmt: skip
    if body.choice is Choice.LEAVE_OUT:
        record.status, record.reason, record.choice = SyncStatus.LEFT_OUT, None, body.choice
        record.updated_at = func.now()
        db.flush()
        done = _sync(record)
        db.commit()
        return done
    return _again(db, principal, connection, decision, body.choice)
