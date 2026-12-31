"""Finding documents: every filter and sort of the list, in any combination. The route
(mizan.documents), Home and other Python code ask here, inside a session that knows its client."""

import base64
import binascii
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from enum import StrEnum
from typing import Any, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import (
    ColumnElement,
    Numeric,
    Text,
    and_,
    any_,
    cast,
    func,
    literal,
    or_,
    select,
    true,
    tuple_,
)
from sqlalchemy.dialects.postgresql import ARRAY, distinct_on
from sqlalchemy.orm import Session

from mizan import metrics
from mizan.metrics import ACTS_FOR, STEPS_OF, STOPPED, Acts, Rows, Step, StoppedBy
from mizan.models import (
    Approval,
    Document,
    GoodsReceipt,
    Invoice,
    PurchaseOrder,
    SheetSyncRecord,
    TrackerConnection,
    Vendor,
)
from mizan.reconciliation.engine import cents

UNKNOWN_VENDOR: Literal["none"] = "none"
INDIA = ZoneInfo("Asia/Kolkata")


class Sort(StrEnum):
    NEWEST = "newest"
    OLDEST = "oldest"
    VENDOR = "vendor"


class Sheet(StrEnum):
    """How far an invoice's last decision is on its way into the Google Sheet in use."""

    NEEDS_CHOICE = "needs_choice"
    NOT_WRITTEN = "not_written"


SHEET_STATUSES = {
    Sheet.NEEDS_CHOICE: ("conflict", "row_missing"),
    Sheet.NOT_WRITTEN: ("queued", "failed", "paused", "needs_reconnect"),
}


@dataclass(frozen=True)
class Filters:
    """The first three fit every document, and so do `status` and the days of upload. An order
    number leaves invoices and goods receipts, and all others only invoices. Days are Indian days,
    and both ends count."""

    q: str = ""
    vendor_id: UUID | Literal["none"] | None = None  # "none": not linked to a vendor
    doc_type: str | None = None
    status: str | None = None
    outcome: str | None = None
    acts: Acts | None = None
    step: Step | None = None
    problems: Sequence[StoppedBy] = ()  # any of them
    sheet: Sheet | None = None
    order_number: str | None = None  # exactly this one
    uploaded_from: date | None = None
    uploaded_to: date | None = None
    dated_from: date | None = None  # the date printed on the invoice, if it is certain
    dated_to: date | None = None
    stopped: bool = False  # only metrics.STOPPED. For Python code: no route has it


@dataclass(frozen=True)
class Found:
    document: Document
    vendor: str | None  # the linked vendor's name, or else the printed one
    order_number: str | None
    total: Decimal | None
    currency: str | None
    outcome: str | None = None
    decision: str | None = None
    step: Step | None = None  # only an invoice has one, and what follows
    acts: Acts | None = None
    problem: StoppedBy | None = None


class InvalidCursor(ValueError):
    pass


def _linked(column: Any) -> ColumnElement[Any]:
    return select(column).where(Vendor.id == Document.vendor_id).scalar_subquery()


_VENDOR = func.coalesce(_linked(Vendor.name), Document.vendor_name)
# Cut, so that a cursor stays short.
_VENDOR_KEY = func.lower(func.left(_VENDOR, 80))


def last_decisions(statuses: Sequence[str]) -> Rows:
    """The documents of the invoices whose last decision is this far on its way into the sheet."""
    last = (
        select(Approval.id, Approval.invoice_id)
        .ext(distinct_on(Approval.invoice_id))
        .order_by(Approval.invoice_id, Approval.created_at.desc(), Approval.id.desc())
        .subquery()
    )
    return (
        select(Invoice.document_id)
        .join(last, last.c.invoice_id == Invoice.id)
        .join(SheetSyncRecord, SheetSyncRecord.decision_id == last.c.id)
        .join(TrackerConnection, TrackerConnection.id == SheetSyncRecord.connection_id)
        .where(TrackerConnection.replaced_at.is_(None), SheetSyncRecord.status.in_(statuses))
    )


def _conditions(filters: Filters) -> list[ColumnElement[bool]]:
    steps = metrics.next_steps()
    found: list[ColumnElement[bool]] = [
        Document.doc_type != "policy"  # they have their own page (mizan.policy_pages)
    ]
    if q := filters.q:  # autoescape: % and _ are ordinary characters
        found.append(
            or_(
                Document.document_number.icontains(q, autoescape=True),
                Document.vendor_name.icontains(q, autoescape=True),
                Document.vendor_id.in_(
                    select(Vendor.id).where(Vendor.name.icontains(q, autoescape=True))
                ),
            )
        )
    if filters.vendor_id == UNKNOWN_VENDOR:
        found.append(Document.vendor_id.is_(None))
    elif filters.vendor_id:
        found.append(Document.vendor_id == filters.vendor_id)
    if filters.doc_type:
        found.append(Document.doc_type == filters.doc_type)
    if filters.status:
        found.append(Document.status == filters.status)
    if filters.outcome:
        found.append(steps.c.outcome == filters.outcome)
    if filters.acts:
        found.append(metrics.among(steps, STEPS_OF[filters.acts]))
    if filters.step:
        found.append(steps.c.step == filters.step.value)
    if filters.problems:
        kinds = literal([problem.value for problem in filters.problems], ARRAY(Text))
        found.append(steps.c.problems.op("&&")(kinds))
    if filters.sheet:
        found.append(Document.id.in_(last_decisions(SHEET_STATUSES[filters.sheet])))
    if filters.order_number:
        naming = (
            select(table.document_id).where(table.po_reference == filters.order_number)
            for table in (Invoice, GoodsReceipt)
        )
        found.append(or_(*(Document.id.in_(documents) for documents in naming)))
    if filters.uploaded_from:
        found.append(Document.created_at >= _midnight(filters.uploaded_from))
    if filters.uploaded_to:
        found.append(Document.created_at < _midnight(filters.uploaded_to + timedelta(days=1)))
    if filters.dated_from:
        found.append(steps.c.printed_date >= filters.dated_from)
    if filters.dated_to:
        found.append(steps.c.printed_date <= filters.dated_to)
    if filters.stopped:
        found.append(metrics.among(steps, STOPPED))
    return found


def _midnight(day: date) -> datetime:
    return datetime.combine(day, time.min, INDIA)


def _chosen(wanted: Rows, filters: Filters, *, with_steps: bool = False) -> Rows:
    """The next step is only worked out if a filter asks for it, or the caller."""
    needs_steps = (
        filters.outcome, filters.acts, filters.step, filters.problems, filters.dated_from,
        filters.dated_to, filters.stopped,
    )  # fmt: skip
    if with_steps or any(needs_steps):
        steps = metrics.next_steps()
        wanted = wanted.join(steps, steps.c.document_id == Document.id)
    return wanted.where(*_conditions(filters))


# ---- One page ----


def _encode(sort: Sort, document_id: UUID, created_at: datetime, name: str | None) -> str:
    position = f"{sort}|{created_at.isoformat()}|{document_id}|"
    position += "-" if name is None else f"={name}"
    return base64.urlsafe_b64encode(position.encode()).decode()


def _decode(sort: Sort, cursor: str) -> tuple[datetime, UUID, str | None]:
    try:
        made_for, at, document_id, name = (
            base64.urlsafe_b64decode(cursor).decode().split("|", maxsplit=3)
        )
        created_at = datetime.fromisoformat(at)
        if made_for != sort or created_at.tzinfo is None or name[:1] not in ("-", "="):
            raise InvalidCursor
        if "\x00" in name:
            raise InvalidCursor
        return created_at, UUID(document_id), name[1:] if name[0] == "=" else None
    except (ValueError, binascii.Error):
        raise InvalidCursor from None


def _after(sort: Sort, cursor: str) -> ColumnElement[bool]:
    created_at, document_id, name = _decode(sort, cursor)
    here = tuple_(Document.created_at, Document.id)
    if sort is Sort.OLDEST:
        return here > (created_at, document_id)
    older = here < (created_at, document_id)
    if sort is Sort.NEWEST:
        return older
    if name is None:
        return and_(_VENDOR_KEY.is_(None), older)
    return or_(_VENDOR_KEY > name, and_(_VENDOR_KEY == name, older), _VENDOR_KEY.is_(None))


_ORDER: dict[Sort, tuple[Any, ...]] = {
    Sort.NEWEST: (Document.created_at.desc(), Document.id.desc()),
    Sort.OLDEST: (Document.created_at, Document.id),
    Sort.VENDOR: (_VENDOR_KEY.asc().nulls_last(), Document.created_at.desc(), Document.id.desc()),
}


def page(
    db: Session, filters: Filters, *, sort: Sort = Sort.NEWEST, cursor: str | None = None,
    limit: int = 25,
) -> tuple[list[Found], str | None]:  # fmt: skip
    """The documents, and the cursor of the next page. Raises InvalidCursor."""
    wanted = _chosen(select(Document.id, Document.created_at, _VENDOR_KEY.label("name")), filters)
    if cursor:
        wanted = wanted.where(_after(sort, cursor))
    # One extra shows whether there is more.
    rows = db.execute(wanted.order_by(*_ORDER[sort]).limit(limit + 1)).all()
    shown = rows[:limit]
    following = _encode(sort, *shown[-1]) if len(rows) > limit else None
    return of(db, [row.id for row in shown]), following


def of(db: Session, ids: Sequence[UUID]) -> list[Found]:
    """These documents, in this order."""
    steps = metrics.next_steps()
    details = (
        select(
            Document,
            _VENDOR.label("vendor"),
            func.coalesce(steps.c.order_number, GoodsReceipt.po_reference).label("order_number"),
            func.coalesce(steps.c.total, PurchaseOrder.grand_total).label("total"),
            func.coalesce(steps.c.currency, PurchaseOrder.currency).label("currency"),
            steps.c.outcome, steps.c.decision, steps.c.step, steps.c.problems,
        )
        .outerjoin(PurchaseOrder, PurchaseOrder.document_id == Document.id)
        .outerjoin(GoodsReceipt, GoodsReceipt.document_id == Document.id)
        .outerjoin(steps, steps.c.document_id == Document.id)
        .where(Document.id.in_(ids))
    )  # fmt: skip
    found = {row.Document.id: _found(row) for row in db.execute(details)}
    return [found[each] for each in ids]


def _found(row: Any) -> Found:
    step = Step(row.step) if row.step else None
    return Found(
        document=row.Document, vendor=row.vendor, order_number=row.order_number, total=row.total,
        currency=row.currency, outcome=row.outcome, decision=row.decision, step=step,
        acts=ACTS_FOR[step] if step else None,
        problem=metrics.main_problem(step, row.problems) if step else None,
    )  # fmt: skip


# ---- Numbers ----


def total(db: Session, filters: Filters) -> int:
    return db.scalar(_chosen(select(func.count()).select_from(Document), filters)) or 0


def by_type(db: Session, filters: Filters) -> dict[str, int]:
    """Only the search and the vendor count, because a tab for a type keeps nothing else."""
    kept = Filters(q=filters.q, vendor_id=filters.vendor_id)
    counted = _chosen(select(Document.doc_type, func.count()), kept).group_by(Document.doc_type)
    return {kind: n for kind, n in db.execute(counted)}


def by_step(db: Session, filters: Filters) -> dict[Step, int]:
    """Also after the other filters, but not `acts` and `step`: those are what is counted."""
    kept = replace(filters, doc_type="invoice", acts=None, step=None)
    steps = metrics.next_steps()
    chosen = _chosen(select(Document.id), kept)
    rows = db.execute(
        select(steps.c.step, func.count())
        .where(steps.c.document_id.in_(chosen))
        .group_by(steps.c.step)
    )
    return {**dict.fromkeys(Step, 0), **{Step(step): n for step, n in rows}}


def vendors(db: Session) -> list[tuple[UUID, str | None]]:
    """Every vendor that has documents, also one that nobody has confirmed, by name."""
    linked = select(Document.vendor_id).where(Document.doc_type != "policy")
    named = select(Vendor.id, Vendor.name).where(Vendor.id.in_(linked))
    return [
        (each, name)
        for each, name in db.execute(
            named.order_by(func.lower(Vendor.name).nulls_last(), Vendor.id)
        )
    ]


# ---- Numbers over many invoices. For Home and Ask Mizan ----


@dataclass(frozen=True)
class Total:
    """In one currency. Different currencies are never added."""

    currency: str
    amount: Decimal
    count: int  # invoices in it

    @property
    def average(self) -> Decimal:
        return cents(self.amount / self.count)


@dataclass(frozen=True)
class Numbers:
    count: int = 0
    stopped: int = 0  # metrics.STOPPED
    totals: Sequence[Total] = ()  # only certain ones. The currency of most invoices first
    without_total: int = 0  # no certain total, or no certain currency
    decided: int = 0  # finally: a hold isn't
    median_days: Decimal | None = None  # from the upload to the final decision


class GroupBy(StrEnum):
    VENDOR = "vendor"
    STEP = "step"
    PROBLEM = "problem"  # an invoice can have several, so it can be in several groups
    MONTH = "month"


class DateOf(StrEnum):
    UPLOAD = "upload"
    PRINTED = "printed"  # on the invoice, if it is certain


@dataclass(frozen=True)
class Group:
    key: str | None  # a vendor's id or "none", a step, a problem, or 2026-12. Null: no certain date
    name: str | None  # a vendor's
    numbers: Numbers


def numbers(db: Session, filters: Filters) -> Numbers:
    """Of all the invoices that these filters leave."""
    return _numbers(db, filters, literal("all"), None).get("all", Numbers(totals=[]))


def groups(
    db: Session, filters: Filters, by: GroupBy, *, date_of: DateOf = DateOf.UPLOAD
) -> list[Group]:
    """In no useful order. A group without an invoice isn't there."""
    steps = metrics.next_steps()
    names: dict[str, str | None] = {}
    kinds = None
    if by is GroupBy.VENDOR:
        key: ColumnElement[Any] = func.coalesce(cast(Document.vendor_id, Text), UNKNOWN_VENDOR)
        names = {str(each): name for each, name in vendors(db)}
    elif by is GroupBy.STEP:
        key = steps.c.step
    elif by is GroupBy.PROBLEM:
        every_kind = literal([kind.value for kind in StoppedBy], ARRAY(Text))
        kinds = select(func.unnest(every_kind).label("kind")).subquery("kinds")
        key = kinds.c.kind
    else:
        days = {
            DateOf.UPLOAD: func.timezone("Asia/Kolkata", Document.created_at),
            DateOf.PRINTED: steps.c.printed_date,
        }
        key = func.to_char(days[date_of], "YYYY-MM")
    found = _numbers(db, filters, key, kinds)
    return [Group(key=each, name=names.get(each or ""), numbers=n) for each, n in found.items()]


def _numbers(
    db: Session, filters: Filters, key: ColumnElement[Any], kinds: Any
) -> dict[str | None, Numbers]:
    steps = metrics.next_steps()
    kept = replace(filters, doc_type="invoice")

    def chosen(*columns: ColumnElement[Any]) -> Rows:
        wanted = _chosen(
            select(key.label("key"), *columns).select_from(Document), kept, with_steps=True
        )
        if kinds is not None:
            wanted = wanted.join(kinds, kinds.c.kind == any_(steps.c.problems))
        return wanted

    certain = steps.c.total_is_certain
    counted = chosen(
        steps.c.currency, func.count(), func.count().filter(metrics.among(steps, STOPPED)),
        func.count().filter(certain), func.sum(steps.c.total).filter(certain),
    )  # fmt: skip
    found: dict[str | None, dict[str, Any]] = {}
    by_size = counted.group_by("key", steps.c.currency).order_by(
        func.count().desc(), steps.c.currency
    )
    for each, currency, count, stopped, with_total, amount in db.execute(by_size):
        one = found.setdefault(each, {"count": 0, "stopped": 0, "totals": [], "without_total": 0})
        one["count"] += count
        one["stopped"] += stopped
        one["without_total"] += count - with_total
        if with_total:
            one["totals"].append(Total(currency, amount, with_total))

    last = (
        select(func.max(Approval.created_at).label("at"))
        .where(Approval.invoice_id == steps.c.invoice_id, Approval.decision != "hold")
        .lateral("final")
    )
    days = func.extract("epoch", last.c.at - Document.created_at) / 86400
    middle = func.round(cast(func.percentile_cont(0.5).within_group(days), Numeric), 1)
    decided = (
        chosen(func.count(), middle)
        .join(last, true())
        .where(steps.c.step == Step.DECIDED.value)
        .group_by("key")
    )
    for each, count, days_taken in db.execute(decided):
        found[each] |= {"decided": count, "median_days": days_taken}
    return {each: Numbers(**one) for each, one in found.items()}
