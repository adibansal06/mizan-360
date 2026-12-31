"""Collects what an invoice is compared with, runs the rules and stores the result.

Files are read in any order, so whenever an order, a receipt or an invoice has been read, every
undecided invoice with that order number is checked again.
"""

import hashlib
import json
from collections.abc import Collection, Mapping, Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import ColumnElement, Engine, Select, exists, false, func, or_, select, text
from sqlalchemy.orm import Session, aliased

from mizan import audit, jobs, records, vendors
from mizan.db import scope_to_org
from mizan.jobs import ClaimedJob
from mizan.models import (
    Approval,
    Case,
    Discrepancy,
    Document,
    GoodsReceipt,
    GrnLine,
    Invoice,
    InvoiceLine,
    Job,
    LineResultRow,
    Org,
    PoLine,
    PurchaseOrder,
    ReconciliationRun,
    Vendor,
)
from mizan.policy_config import active_policy
from mizan.reconciliation import gst
from mizan.reconciliation.engine import (
    NOT_BUILT,
    VERSION,
    Billed,
    ChargeIn,
    EarlierInvoice,
    InvoiceLineIn,
    OrderIn,
    OrderLineIn,
    OtherInvoice,
    Printed,
    ReceiptIn,
    ReceiptLineIn,
    ReconInput,
    Result,
    RuleConfig,
    reconcile,
)
from mizan.reconciliation.invoice_numbers import is_similar
from mizan.records import Current, CurrentRow

_MATCHED = ("MATCHED", "MATCHED_WITHIN_TOLERANCE")


# ---- What is stored about an invoice ----


def current(db: Session, invoice_id: UUID) -> ReconciliationRun | None:
    return db.scalar(
        select(ReconciliationRun)
        .where(ReconciliationRun.invoice_id == invoice_id)
        .order_by(ReconciliationRun.run_no.desc())
        .limit(1)
    )


def reasons_of(db: Session, run_id: UUID) -> Sequence[Discrepancy]:
    """Worst first."""
    return db.scalars(
        select(Discrepancy).where(Discrepancy.run_id == run_id).order_by(Discrepancy.position)
    ).all()


def lines_of(db: Session, run_id: UUID) -> Sequence[LineResultRow]:
    return db.scalars(
        select(LineResultRow).where(LineResultRow.run_id == run_id).order_by(LineResultRow.line)
    ).all()


def hash_of(snapshot: dict[str, Any]) -> str:
    text_ = json.dumps(snapshot, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text_.encode()).hexdigest()


def lock_order_of(db: Session, document: Document) -> None:
    """Until the transaction ends, nobody else checks an invoice of this order. Otherwise two
    invoices could each miss the other's quantity and both pass. Take `vendors.lock` before it,
    never after. A decision needs only that one, because every check takes it too."""
    lock_orders(db, document, [order_number(db, document.id)])


def lock_orders(db: Session, document: Document, numbers: Collection[str | None]) -> None:
    """The locks of several orders that one document names, before and after a correction. Always
    in the same sequence, so two people who need the same orders never wait for each other."""
    invoice = db.scalar(select(Invoice.id).where(Invoice.document_id == document.id))
    alone = str(invoice or document.id)
    for order in sorted({number or alone for number in numbers}):
        _lock(db, document.org_id, order)


def _lock(db: Session, org_id: UUID, order: str) -> None:
    key = f"order:{org_id}:{order}"
    db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": key})


# ---- The job ----


def check_invoices(db: Session, job: ClaimedJob) -> None:
    """The `reconcile` job: finds the vendor of every document of the order, then checks its
    invoices. Safe to run twice: a check that changes nothing adds no run.

    The checks of one client wait for each other. A duplicate can name any order, so with the
    order's lock alone two copies could each miss the other, or be checked against old values."""
    document_id = UUID(job.payload["document_id"])
    document = db.scalars(select(Document).where(Document.id == document_id)).one()
    vendors.lock(db, job.org_id)
    number = order_number(db, document_id)
    lock_orders(db, document, [number])
    if order_number(db, document_id) != number:
        return  # corrected while we waited, so we hold the wrong lock. That queued new checks
    unlinked = _unlinked(db, document).execution_options(populate_existing=True)
    for each in db.scalars(unlinked).all():
        if each.doc_type != "invoice" or not db.scalar(decided_invoices(db, each)):
            vendors.link_by_gstin(db, each)
    if number is not None:
        concerned = Invoice.po_reference == number
    else:
        concerned = Invoice.document_id == document_id
    policy = active_policy(db)
    config = RuleConfig.model_validate(policy.params)
    # A decided invoice keeps the result that a person has decided on.
    undecided = select(Invoice).where(concerned, ~_decided()).order_by(Invoice.id)
    checked = db.scalars(undecided).all()
    for invoice in checked:
        snapshot = load(db, invoice)
        _store(db, invoice, policy.id, snapshot, config)
    _check_copies(db, job.org_id, checked, job.id)


def is_up_to_date(db: Session, invoice: Invoice, run: ReconciliationRun) -> bool:
    """Would a check now use exactly what this result was based on? It also finds what no waiting
    check of this order shows, such as a copy on another order."""
    now = hash_of(load(db, invoice).model_dump(mode="json"))
    return (run.rule_config_id, run.snapshot_hash, run.engine_version) == (
        active_policy(db).id, now, VERSION,
    )  # fmt: skip


def after_final_decision(db: Session, invoice: Invoice, decision: UUID) -> None:
    """Queues a check of the undecided invoices on the same order, and of those that this one may
    be a copy of: a paid invoice counts from now on, and a rejected one no longer does."""
    if others := undecided_invoices(db, [invoice.po_reference]):
        vendors.check_documents(db, invoice.org_id, {others[0].document_id})  # checks all of them
    _check_copies(db, invoice.org_id, [invoice], decision)


def _check_copies(db: Session, org_id: UUID, checked: Sequence[Invoice], because: UUID) -> None:
    """Queues a check of every invoice on another order whose duplicates are no longer those that
    its result names, because one of these has arrived or changed. That check then stores the new
    ones, so this ends."""
    done = {invoice.id for invoice in checked}
    others: dict[UUID, Invoice] = {}
    for invoice in checked:
        naming = select(ReconciliationRun.invoice_id).where(
            ReconciliationRun.snapshot["copies"].contains([{"invoice_id": str(invoice.id)}])
        )
        vendor_id = _vendor_of(db, invoice.document_id)
        same_vendor = select(Document.id).where(
            or_(Document.vendor_id == vendor_id, Document.vendor_id.is_(None))
        )
        found = select(Invoice).where(
            or_(Invoice.id.in_(naming), Invoice.document_id.in_(same_vendor)), ~_decided()
        )
        others |= {o.id: o for o in db.scalars(found) if o.id not in done}
    for other in sorted(others.values(), key=lambda o: o.id):
        last = current(db, other.id)
        if last is None:
            continue  # its first check is in the queue
        now = [copy.model_dump(mode="json") for copy in _copies(db, other)]
        if now != last.snapshot.get("copies", []):
            jobs.enqueue(
                db, "reconcile", {"document_id": str(other.document_id)}, org_id=org_id,
                key=f"{records.check_prefix(other.document_id)}{because}",
            )  # fmt: skip


def check_old_results(engine: Engine) -> int:
    """Queues a check of every undecided invoice whose result comes from an older version of the
    rules. The worker calls this when it starts. Each result is queued once, however often."""
    queued = 0
    with Session(engine) as db:
        orgs = db.scalars(select(Org.id)).all()
    for org_id in orgs:
        with Session(engine) as db, db.begin():
            scope_to_org(db, org_id)
            newer = aliased(ReconciliationRun)
            old = (
                select(Invoice.document_id, ReconciliationRun.id)
                .join(ReconciliationRun, ReconciliationRun.invoice_id == Invoice.id)
                .where(
                    ReconciliationRun.engine_version != VERSION,
                    ~exists().where(
                        newer.invoice_id == ReconciliationRun.invoice_id,
                        newer.run_no > ReconciliationRun.run_no,
                    ),
                    ~_decided(),
                )
                .order_by(ReconciliationRun.id)
            )
            for document_id, run_id in db.execute(old).all():
                queued += jobs.enqueue(
                    db, "reconcile", {"document_id": str(document_id)}, org_id=org_id,
                    key=f"{records.check_prefix(document_id)}rules-{VERSION}:{run_id}",
                )  # fmt: skip
    return queued


def _rejected() -> Any:
    return exists().where(Approval.invoice_id == Invoice.id, Approval.decision == "reject")


def _unlinked(db: Session, document: Document) -> Select[Document]:
    """This document and all others of its order that have no vendor yet."""
    unlinked = (
        select(Document)
        .where(Document.vendor_id.is_(None))
        .order_by(Document.created_at, Document.id)
    )
    return unlinked.where(Document.id.in_(_of_same_order(db, document)))


def _of_same_order(db: Session, document: Document) -> Select[UUID]:
    """The ids of this document and of all others of its order."""
    number = order_number(db, document.id)
    same = [Document.id == document.id]
    if number is not None:
        same += [
            Document.id.in_(select(Invoice.document_id).where(Invoice.po_reference == number)),
            Document.id.in_(
                select(PurchaseOrder.document_id).where(PurchaseOrder.document_number == number)
            ),
            Document.id.in_(
                select(GoodsReceipt.document_id).where(GoodsReceipt.po_reference == number)
            ),
        ]
    return select(Document.id).where(or_(*same))


def last_check(db: Session, document: Document) -> Job | None:
    """The check that says how up to date the results of this order are: one that is waiting or
    running, or else the last one that ended. Each checks every invoice of the order, whichever
    document caused it. `jobs` has no row-level security, so this names the client."""
    ids = [str(each) for each in db.scalars(_of_same_order(db, document))]
    is_waiting = Job.status.in_(("queued", "running"))
    return db.scalar(
        select(Job)
        .where(
            Job.org_id == document.org_id,
            Job.type == "reconcile",
            Job.payload["document_id"].astext.in_(ids),
        )
        .order_by(is_waiting.desc(), Job.updated_at.desc(), Job.created_at.desc(), Job.id)
        .limit(1)
        .execution_options(populate_existing=True)
    )


def undecided_invoices(db: Session, numbers: Collection[str | None]) -> Sequence[Invoice]:
    """Of these orders. A hold isn't a final decision."""
    named = [number for number in numbers if number is not None]
    return db.scalars(
        select(Invoice).where(Invoice.po_reference.in_(named), ~_decided()).order_by(Invoice.id)
    ).all()


def open_invoices(db: Session) -> list[tuple[UUID, str | None]]:
    """The document and the order number of every invoice without a final decision."""
    found = select(Invoice.document_id, Invoice.po_reference).where(~_decided())
    return [(document_id, number) for document_id, number in db.execute(found)]


def check_open_invoices(db: Session, org_id: UUID) -> int:
    """Queues a check of all of them, each order once, because one check looks at every invoice of
    its order. Gives the number of invoices."""
    found = open_invoices(db)
    one_of_each = {number or str(document_id): document_id for document_id, number in found}
    vendors.check_documents(db, org_id, set(one_of_each.values()))
    return len(found)


def is_decided(db: Session, invoice: Invoice) -> bool:
    """Then it is never checked again. A hold isn't a final decision."""
    return bool(db.scalar(select(exists().where(Invoice.id == invoice.id, _decided()))))


def _decided() -> Any:
    return exists().where(Approval.invoice_id == Invoice.id, Approval.decision != "hold")


def _paid() -> Any:
    """Cleared or approved."""
    return exists().where(
        Approval.invoice_id == Invoice.id, Approval.decision.not_in(("hold", "reject"))
    )


def has_paid(db: Session, vendor_id: UUID) -> bool:
    """Was any invoice of this vendor ever cleared or approved?"""
    of_vendor = select(Document.id).where(Document.vendor_id == vendor_id)
    paid = select(Invoice.id).where(Invoice.document_id.in_(of_vendor), _paid())
    return db.scalar(paid.limit(1)) is not None


def keeps_from_correcting(db: Session, document: Document, numbers: Collection[str | None]) -> bool:
    """Is there a decision that needs the values as they are?

    An invoice with any final decision can't be corrected. An order or a receipt can't once an
    invoice that uses it is cleared or approved. A rejected one doesn't count: nothing was
    paid, and its result keeps the values it was based on. A withdrawal is refused then too
    (policy, sections 4a and 6).
    """
    if document.doc_type == "invoice":
        concerned = select(Invoice.id).where(Invoice.document_id == document.id, _decided())
    else:
        named = [number for number in numbers if number is not None]
        concerned = select(Invoice.id).where(Invoice.po_reference.in_(named), _paid())
    return db.scalar(concerned.limit(1)) is not None


def decided_invoices(db: Session, document: Document) -> Select[UUID]:
    """Invoices with a final decision that is based on this document."""
    number = order_number(db, document.id)
    concerned: ColumnElement[bool]
    if document.doc_type == "invoice":
        concerned = Invoice.document_id == document.id
    elif number is not None:
        concerned = Invoice.po_reference == number
    else:  # nothing can use it
        concerned = false()
    return select(Invoice.id).where(concerned, _decided()).limit(1)


def order_number(db: Session, document_id: UUID) -> str | None:
    """The number of the order that this document is, or names."""
    for column, table in (
        (Invoice.po_reference, Invoice),
        (PurchaseOrder.document_number, PurchaseOrder),
        (GoodsReceipt.po_reference, GoodsReceipt),
    ):
        number: str | None = db.scalar(select(column).where(table.document_id == document_id))
        if number is not None:
            return number
    return None


def _store(
    db: Session, invoice: Invoice, policy_id: UUID, snapshot: ReconInput, config: RuleConfig
) -> None:
    stored = snapshot.model_dump(mode="json")
    snapshot_hash = hash_of(stored)
    last = current(db, invoice.id)
    same = (policy_id, snapshot_hash, VERSION)
    if last and (last.rule_config_id, last.snapshot_hash, last.engine_version) == same:
        return
    result = reconcile(snapshot, config)
    run = ReconciliationRun(
        invoice_id=invoice.id,
        run_no=last.run_no + 1 if last else 1,
        rule_config_id=policy_id,
        outcome=result.outcome,
        snapshot=stored,
        snapshot_hash=snapshot_hash,
        engine_version=VERSION,
        limits=config.model_dump(mode="json"),
        not_checked=result.not_checked,
    )
    db.add(run)
    db.flush()
    _store_details(db, run.id, result)
    if result.outcome in _MATCHED:
        _close_case(db, run, last)
    else:
        _open_case(db, run)


# A case that waits for nothing else needs no person once the invoice matches.
_CLOSES_BY_ITSELF = frozenset({"vendor_unconfirmed", "checks_not_built"})


def _case_of(db: Session, run: ReconciliationRun) -> Case | None:
    return db.scalar(
        select(Case)
        .where(Case.invoice_id == run.invoice_id)
        .execution_options(populate_existing=True)
    )


def _close_case(db: Session, run: ReconciliationRun, last: ReconciliationRun | None) -> None:
    """Only if the result before this one had no other reason, and no person has put the invoice on
    hold. Closing isn't a decision: the invoice still has to be cleared by a person."""
    case = _case_of(db, run)
    if case is None or case.status != "open" or last is None:
        return
    why = {reason.code or reason.rule_id or "" for reason in reasons_of(db, last.id)
           if reason.outcome not in _MATCHED}  # fmt: skip
    if not why or not why <= _CLOSES_BY_ITSELF:
        return
    if db.scalar(select(Approval.id).where(Approval.invoice_id == run.invoice_id).limit(1)):
        return
    case.status, case.closed_because, case.updated_at = "closed", sorted(why), func.now()
    _record(db, "case.closed", run, was_open_for=sorted(why))


def _open_case(db: Session, run: ReconciliationRun) -> None:
    case = _case_of(db, run)
    if case is None:
        db.add(Case(invoice_id=run.invoice_id))
    elif case.status == "closed":
        case.status, case.closed_because, case.updated_at = "open", None, func.now()
        _record(db, "case.opened_again", run)
    db.flush()


def _record(db: Session, action: str, run: ReconciliationRun, **more: list[str]) -> None:
    audit.record(
        db, action, entity_type="invoice", entity_id=run.invoice_id, org_id=run.org_id,
        after={"run_id": str(run.id), "outcome": run.outcome, **more},
    )  # fmt: skip


def _store_details(db: Session, run_id: UUID, result: Result) -> None:
    for line in result.lines:
        values = line.model_dump(exclude={"receipts"})
        receipts = [source.model_dump(mode="json") for source in line.receipts]
        db.add(LineResultRow(run_id=run_id, receipts=receipts, **values))
    for position, reason in enumerate(result.reasons, start=1):
        db.add(
            Discrepancy(
                run_id=run_id, position=position, line=reason.line, outcome=reason.outcome,
                rule_id=reason.rule, code=reason.code, rule_version=reason.version,
                values=reason.values, difference=reason.difference, limits=reason.limits,
                sentence=reason.sentence,
            )
        )  # fmt: skip
    db.flush()


# ---- The snapshot ----


def _vendor_of(db: Session, document_id: UUID) -> UUID | None:
    return db.scalar(select(Document.vendor_id).where(Document.id == document_id))


def _compared_with(
    db: Session, invoice: Invoice
) -> tuple[Sequence[PurchaseOrder], PurchaseOrder | None, list[GoodsReceipt], list[Invoice]]:
    """Every order with its number, the one that is used, its receipts and the earlier invoices."""
    number = invoice.po_reference
    if number is None:
        return [], None, [], []
    orders = db.scalars(select(PurchaseOrder).where(PurchaseOrder.document_number == number)).all()
    if len(orders) != 1:  # Mizan never picks one of several: then there is nothing to compare with
        return orders, None, [], []
    receipts = db.scalars(select(GoodsReceipt).where(GoodsReceipt.po_reference == number)).all()
    return orders, orders[0], sorted(receipts, key=_sort_key), _earlier(db, invoice)


def used_by(db: Session, invoice: Invoice) -> list[records.Record]:
    """The invoice, and everything its result depends on."""
    _, order, receipts, earlier = _compared_with(db, invoice)
    return [invoice, *([order] if order else []), *receipts, *earlier]


def load(db: Session, invoice: Invoice) -> ReconInput:
    vendor_id = _vendor_of(db, invoice.document_id)
    orders, order, receipts, earlier = _compared_with(db, invoice)
    values = records.values_of(db, invoice.run_id)
    return ReconInput(
        invoice_id=invoice.id,
        po_reference=invoice.po_reference,
        currency=invoice.currency,
        lines=[
            InvoiceLineIn(id=row.id, position=row.position, unit_price=row.unit_price,
                          amount=row.amount, discount=row.discount, tax_rate=row.tax_rate,
                          **_billed(row, read), **_unit(row, read))
            for row, read in _invoice_lines(db, invoice)
        ],
        vendor_id=vendor_id,
        vendor_confirmed=db.scalar(select(Vendor.status).where(Vendor.id == vendor_id))
        == "confirmed",
        orders_found=len(orders),
        order=_order(db, order) if order else None,
        receipts=[_receipt(db, receipt) for receipt in receipts],
        earlier=[
            EarlierInvoice(
                lines=[Billed(**_billed(row, read)) for row, read in _invoice_lines(db, other)],
                **_document(db, other),
            )
            for other in earlier
        ],
        not_built=list(NOT_BUILT),
        printed=Printed(**{name: getattr(invoice, name) for name in Printed.model_fields}),
        unsure=_unsure(values.header),
        charges=[
            ChargeIn(description=row.cells["description"].value, amount=row.cells["amount"].value,
                     unchecked=_unchecked(row))
            for row in values.rows if row.kind == "charge"
        ],
        gst_rates=list(gst.RATES),
        state_codes=list(gst.STATE_CODES),
        document_date=invoice.document_date,
        copies=_copies(db, invoice),
        **_document(db, invoice),
    )  # fmt: skip


def _sort_key(record: Invoice | GoodsReceipt) -> tuple[Any, ...]:
    """By date, then number, so that it doesn't matter which file was uploaded first. Without a
    date it comes last: nobody counts it as earlier, and it counts all the others."""
    day = record.document_date
    return (
        day is None, day and day.isoformat(), record.document_number or "", record.created_at,
        record.id,
    )  # fmt: skip


def _earlier(db: Session, invoice: Invoice) -> list[Invoice]:
    """Invoices on the same order that count before this one: every one that is cleared or
    approved, whatever its date, or the same goods would be paid twice. And every undecided one
    that comes before it. A rejected one never counts."""
    others = db.execute(
        select(Invoice, _paid()).where(
            Invoice.po_reference == invoice.po_reference, Invoice.id != invoice.id, ~_rejected()
        )
    ).all()
    before = [o for o, is_paid in others if is_paid or _sort_key(o) < _sort_key(invoice)]
    return sorted(before, key=_sort_key)


def _copies(db: Session, invoice: Invoice) -> list[OtherInvoice]:
    """The invoices that this one could be a duplicate of: of the same vendor, or of one that is
    only suggested, with a similar number or the same order.

    Only those that came in before this one, so the original isn't stopped by its copy. The date
    can't say which one that is, because a copy has the same. One that is cleared or approved
    counts whenever it came in, or an original that arrives late would be paid again.
    """
    document = db.get_one(Document, invoice.document_id)
    possible = [document.vendor_id] if document.vendor_id else []
    if not possible and (printed := vendors.printed_on(db, document)):
        possible = [vendor.id for vendor, _ in vendors.suggestions(db, printed)]
    if not possible:
        return []
    came_before = or_(
        Document.created_at < document.created_at,
        (Document.created_at == document.created_at) & (Document.id < document.id),
        _paid(),
    )
    rows = db.execute(
        select(Invoice, _rejected())
        .join(Document, Document.id == Invoice.document_id)
        .where(Document.vendor_id.in_(possible), Invoice.id != invoice.id, came_before)
        .order_by(Document.created_at, Document.id)
    )
    ours, order = invoice.document_number or "", invoice.po_reference
    return [
        OtherInvoice(
            invoice_id=other.id, document_id=other.document_id, number=other.document_number,
            document_date=other.document_date, grand_total=other.grand_total,
            currency=other.currency, po_reference=other.po_reference, is_rejected=rejected,
            unsure=_doubts(db, other),
        )
        for other, rejected in rows
        if (order is not None and other.po_reference == order)
        or is_similar(ours, other.document_number or "")
    ]  # fmt: skip


def _doubts(db: Session, other: Invoice) -> list[str]:
    header = records.values_of(db, other.run_id).header
    names = {"number": "document_number", "document_date": "document_date",
             "grand_total": "grand_total"}  # fmt: skip
    return [name for name, field in names.items() if not header[field].is_sure]


def _document(db: Session, record: Invoice | PurchaseOrder | GoodsReceipt) -> dict[str, Any]:
    unchecked = [
        name
        for name, field in sorted(records.values_of(db, record.run_id).header.items())
        # An invoice that prints no order number is on HOLD for that. There is nothing to check.
        if field.needs_check
        and not (
            isinstance(record, Invoice) and (name, field.problem) == ("po_reference", "not_present")
        )
    ]
    return {
        "number": record.document_number,
        "unchecked": unchecked,
        "unreadable_pages": records.unreadable_pages(db, record.document_id),
    }


def _unchecked(read: CurrentRow) -> list[str]:
    return sorted(name for name, cell in read.cells.items() if cell.needs_check)


def _sure(read: CurrentRow, name: str) -> bool:
    """Found on the page, or settled by a person. Item code and goods or service aren't critical
    fields, but a wrong one would compare the wrong lines or skip the receipt, so an unsure one
    isn't used."""
    return read.cells[name].is_sure


def _unsure(cells: Mapping[str, Current]) -> list[str]:
    """Everything that is printed but not certain, critical or not. What isn't printed is no
    doubt: the rules know which values an invoice may leave out."""
    return sorted(
        name for name, cell in cells.items()
        if not cell.is_sure and (cell.confidence, cell.problem) != ("missing", "not_present")
    )  # fmt: skip


def _unit(row: InvoiceLine | PoLine, read: CurrentRow) -> dict[str, Any]:
    return {"unit": row.unit, "unsure": _unsure(read.cells)}


def _billed(row: InvoiceLine | PoLine, read: CurrentRow) -> dict[str, Any]:
    # `po_line` stays empty: what is read as `line_no` may be the document's own serial number.
    return {
        "item_code": row.item_code if _sure(read, "item_code") else None,
        "qty": row.qty,
        "unchecked": _unchecked(read),
    }


def _invoice_lines(db: Session, invoice: Invoice) -> list[tuple[InvoiceLine, CurrentRow]]:
    """Charges such as freight aren't compared with the order's lines (EXTRA_CHARGE)."""
    rows = db.scalars(
        select(InvoiceLine)
        .where(InvoiceLine.invoice_id == invoice.id, InvoiceLine.line_kind == "item")
        .order_by(InvoiceLine.position)
    )
    read = _read_rows(db, invoice)
    return [(row, read[row.extracted_line_id]) for row in rows]


def _read_rows(db: Session, record: records.Record) -> dict[UUID, CurrentRow]:
    return {row.id: row for row in records.values_of(db, record.run_id).rows}


def _order(db: Session, order: PurchaseOrder) -> OrderIn:
    rows = db.scalars(
        select(PoLine).where(PoLine.purchase_order_id == order.id).order_by(PoLine.position)
    )
    read = _read_rows(db, order)
    return OrderIn(
        document_id=order.document_id,
        vendor_id=_vendor_of(db, order.document_id),
        currency=order.currency,
        buyer_gstin=order.buyer_gstin,
        unsure=_unsure(records.values_of(db, order.run_id).header),
        lines=[
            OrderLineIn(
                id=row.id, position=row.position, line_no=row.line_no, unit_price=row.unit_price,
                tax_rate=row.tax_rate,
                receipt_required=(
                    row.receipt_required
                    if _sure(read[row.extracted_line_id], "goods_or_service")
                    else None
                ),
                **_billed(row, read[row.extracted_line_id]),
                **_unit(row, read[row.extracted_line_id]),
            )
            for row in rows
        ],
        **_document(db, order),
    )  # fmt: skip


def _receipt(db: Session, receipt: GoodsReceipt) -> ReceiptIn:
    rows = db.scalars(
        select(GrnLine).where(GrnLine.goods_receipt_id == receipt.id).order_by(GrnLine.position)
    )
    read = _read_rows(db, receipt)
    return ReceiptIn(
        document_id=receipt.document_id,
        vendor_id=_vendor_of(db, receipt.document_id),
        lines=[
            ReceiptLineIn(
                position=row.position, accepted_qty=row.accepted_qty,
                unchecked=_unchecked(read[row.extracted_line_id]),
                item_code=(
                    row.item_code if _sure(read[row.extracted_line_id], "item_code") else None
                ),
            )
            for row in rows
        ],
        **_document(db, receipt),
    )  # fmt: skip
