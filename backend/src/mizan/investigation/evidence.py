"""Collects what a result is based on, for one explanation. All of it is code: the AI chooses
nothing, not even the question to the policies.

R: the reasons of the result. E: the values they are about, as printed. P: sections of the policies.
Only what the reasons need, and without GSTIN, PAN, email addresses and phone numbers.
"""

import re
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from mizan import records
from mizan.extraction.fields import NUMERIC, SPECS
from mizan.investigation.questions import QUESTIONS, topic_of
from mizan.logging import mask_text
from mizan.models import (
    Discrepancy,
    GoodsReceipt,
    Invoice,
    InvoiceLine,
    PoLine,
    PurchaseOrder,
    ReconciliationRun,
)
from mizan.reconciliation import runs
from mizan.reconciliation.engine import ReconInput, order_line_of
from mizan.records import Current, CurrentRow, Record
from mizan.search import Answer as Sections

SECTIONS_PER_QUESTION = 2
MAX_VALUES = 60  # a long invoice whose lines don't add up


class ResultChanged(Exception):
    """The documents no longer say what this result was based on. A new one is on its way."""


class _Evidence(BaseModel):
    model_config = ConfigDict(frozen=True)


class RuleReason(_Evidence):
    id: str
    outcome: str
    rule: str | None
    code: str | None
    line: int | None
    sentence: str
    difference: str | None
    limits: dict[str, str]


class Value(_Evidence):
    id: str
    about: list[str]  # the ids of the reasons
    document_id: UUID
    document_type: str
    number: str | None  # of the document
    page: int | None  # null: a person gave a value that wasn't read from a page
    line: int | None  # the row on that document
    line_kind: Literal["line", "charge"] | None
    name: str
    kind: str  # mizan.extraction.parse
    text: str | None  # exactly as printed. Null: nothing was read there
    value: str | None  # what counts now. Null: not certain, or not printed, says a person
    currency: str | None
    is_certain: bool
    changed_by_person: bool


class PolicyText(_Evidence):
    id: str
    about: list[str]
    policy_id: UUID
    title: str
    version: int
    page: int
    heading: str
    text: str
    for_vendor: bool  # the supplier's own agreement


class Missing(_Evidence):
    code: Literal["order", "receipt", "value", "page", "vendor", "lines", "policy"]
    text: str


class Pack(_Evidence):
    reasons: list[RuleReason]
    values: list[Value]
    policies: list[PolicyText]
    missing: list[Missing]
    keyword_only: bool

    @property
    def is_usable(self) -> bool:
        """The reasons alone only repeat what the page says already."""
        return bool(self.values or self.policies)


# ---- What each reason needs ----


@dataclass(frozen=True)
class _Needs:
    """The names of values: in the header of each document, and in the row that the reason is
    about."""

    header: Mapping[str, Sequence[str]] = field(default_factory=dict)
    line: Mapping[str, Sequence[str]] = field(default_factory=dict)


_TAXES = ("cgst_rate", "cgst", "sgst_rate", "sgst", "igst_rate", "igst", "tax_total")
_RATES = ("cgst_rate", "sgst_rate", "igst_rate")
_TOTALS = ("subtotal", "discount", *_TAXES, "round_off", "grand_total")
_COPY = ("document_number", "document_date", "po_reference", "grand_total")
_QTY = _Needs(
    line={"invoice": ("description", "qty"), "purchase_order": ("qty",),
          "goods_receipt": ("received_qty", "rejected_qty", "accepted_qty"), "earlier": ("qty",)}
)  # fmt: skip
_PAIR = _Needs(line={"invoice": ("item_code", "description"), "every_order_line": ("item_code",)})

# By code if it has an entry, or else by rule. TRUST_GATE and `value_needed` name their values.
_NEEDS: Mapping[str, _Needs] = {
    "PRICE_VARIANCE": _Needs(
        line={"invoice": ("description", "unit_price"), "purchase_order": ("unit_price",)}
    ),
    "QTY_VS_RECEIVED": _QTY,
    "QTY_VS_ORDERED": _QTY,
    "LINE_ARITHMETIC": _Needs(
        line={"invoice": ("description", "qty", "unit_price", "discount", "amount")}
    ),
    "TOTALS": _Needs(header={"invoice": _TOTALS}, line={"invoice": ("amount",)}),
    "EXTRA_CHARGE": _Needs(),  # its own row, below
    "GST_RATE": _Needs(
        header={"invoice": _RATES},
        line={"invoice": ("description", "tax_rate", "amount"), "purchase_order": ("tax_rate",)},
    ),
    "GST_HEAD": _Needs(
        header={"invoice": ("vendor_gstin", "place_of_supply", "buyer_gstin", *_TAXES)}
    ),
    "GSTIN_VALID": _Needs(header={"invoice": ("vendor_name", "vendor_gstin")}),
    "BUYER": _Needs(
        header={"invoice": ("buyer_name", "buyer_gstin"),
                "purchase_order": ("buyer_name", "buyer_gstin")}
    ),
    "CURRENCY": _Needs(header={"invoice": ("currency",), "purchase_order": ("currency",)}),
    "UNIT": _Needs(line={"invoice": ("description", "unit"), "purchase_order": ("unit",)}),
    "VENDOR_CONSISTENCY": _Needs(
        header={"invoice": ("vendor_name", "po_reference"), "purchase_order": ("vendor_name",),
                "goods_receipt": ("vendor_name",)}
    ),
    "DUPLICATE_HARD": _Needs(header={"invoice": _COPY, "copy": _COPY}),
    "DUPLICATE_SOFT": _Needs(header={"invoice": _COPY, "copy": _COPY}),
    "awaiting_receipt": _Needs(
        line={"invoice": ("description", "qty"), "purchase_order": ("qty", "goods_or_service")}
    ),
    "awaiting_classification": _Needs(
        header={"invoice": ("po_reference",)}, line={"every_invoice_line": ("description",)}
    ),
    "several_orders": _Needs(header={"invoice": ("po_reference",)}),
    "vendor_unconfirmed": _Needs(header={"invoice": ("vendor_name", "vendor_gstin")}),
    "line_unpaired": _PAIR,
    "line_ambiguous": _PAIR,
    "line_conflict": _PAIR,
    "line_split": _Needs(
        line={"invoice": ("item_code", "description", "qty"),
              "purchase_order": ("item_code", "qty")}
    ),
    "goods_or_service_unknown": _Needs(
        line={"invoice": ("description",), "purchase_order": ("description", "goods_or_service")}
    ),
    "receipt_unclear": _Needs(line={"named_document": ("item_code", "accepted_qty")}),
    "earlier_invoice_unclear": _Needs(line={"named_document": ("item_code", "qty")}),
    "quantity_not_positive": _Needs(line={"invoice": ("description", "qty")}),
}  # fmt: skip


# ---- Masking ----


def masked(text: str, keep: Collection[str] = ()) -> str:
    """`keep`: numbers of documents. A long one can look like a phone number."""
    names = sorted((name for name in keep if mask_text(name) in (name, "[PHONE]")), key=len)
    if not names:
        return mask_text(text)
    parts = re.split(f"({'|'.join(map(re.escape, reversed(names)))})", text)
    return "".join(part if n % 2 else mask_text(part) for n, part in enumerate(parts))


# ---- Collecting ----


@dataclass
class _Read:
    """A document as it counts now, with its rows."""

    record: Record
    doc_type: str
    header: Mapping[str, Current]
    rows: Sequence[CurrentRow]
    names: dict[int, str] = field(default_factory=dict)

    @property
    def what(self) -> str:
        words = {"invoice": "invoice", "purchase_order": "order", "goods_receipt": "goods receipt"}
        return f"{words[self.doc_type]} {self.record.document_number or 'without a number'}"


def _read(db: Session, record: Record) -> _Read:
    values = records.values_of(db, record.run_id)
    return _Read(record, values.doc_type, values.header, values.rows)


@dataclass
class Draft:
    """Everything but the policies, which need a call to the embedding service."""

    reasons: list[RuleReason]
    values: list[Value]
    missing: list[Missing]
    topics: dict[str, list[str]]  # for the policies: the topic, and the reasons that are about it
    no_policy_for: list[str]
    vendor_id: UUID | None  # only a confirmed one
    on: date


def day_of(run: ReconciliationRun) -> date:
    """The day on which Mizan checked the invoice, in Indian time."""
    return run.created_at.astimezone(ZoneInfo("Asia/Kolkata")).date()


def _is_within(stored: Any, now: Any) -> bool:
    """Does `now` say the same as everything that was stored? An older snapshot holds less."""
    if isinstance(stored, dict) and isinstance(now, dict):
        return all(name in now and _is_within(value, now[name]) for name, value in stored.items())
    if isinstance(stored, list) and isinstance(now, list):
        return len(stored) == len(now) and all(map(_is_within, stored, now))
    return bool(stored == now)


# Who the vendor is can change after a decision, and other invoices can arrive. Neither changes what
# these documents say. The earlier invoices and the copies are compared one by one.
_NOT_COMPARED = ("vendor_id", "vendor_confirmed", "not_built", "orders_found", "receipts",
                 "earlier", "copies", "gst_rates", "state_codes")  # fmt: skip


def _check_unchanged(stored: dict[str, Any], now: dict[str, Any]) -> None:
    ours = {name: value for name, value in stored.items() if name not in _NOT_COMPARED}
    order = {**(ours.pop("order") or {})}
    order.pop("vendor_id", None)
    same = _is_within(ours, now) and _is_within(order, now["order"] or {})
    receipts = {receipt["document_id"]: receipt for receipt in now["receipts"]}
    for receipt in stored["receipts"]:
        old = {name: value for name, value in receipt.items() if name != "vendor_id"}
        same = same and _is_within(old, receipts.get(receipt["document_id"]))
    if not same:
        raise ResultChanged


class _Collector:
    def __init__(self, db: Session, invoice: Invoice, run: ReconciliationRun) -> None:
        now = runs.load(db, invoice)
        _check_unchanged(run.snapshot, now.model_dump(mode="json"))
        self.db, self.run = db, run
        self.snapshot = ReconInput.model_validate(run.snapshot)
        self.invoice = _read(db, invoice)
        order = self.snapshot.order
        self.order = self._document(PurchaseOrder, order.document_id) if order else None
        self.receipts = {
            receipt.document_id: read
            for receipt in self.snapshot.receipts
            if (read := self._document(GoodsReceipt, receipt.document_id))
        }
        # The snapshot has no id for these, so they are found again by what they billed.
        others = [each for each in runs.used_by(db, invoice)[1:] if isinstance(each, Invoice)]
        self.earlier = [
            (billed, _read(db, other))
            for billed, other in zip(now.earlier, others, strict=True)
            if billed in self.snapshot.earlier
        ]
        if len(self.earlier) != len(self.snapshot.earlier):
            raise ResultChanged
        self.positions = {
            row.id: row.position
            for row in db.scalars(select(PoLine).where(PoLine.id.in_(self._order_line_ids())))
        }
        self.reasons: list[RuleReason] = []
        self.missing: list[Missing] = []
        self._values: dict[tuple[UUID, str | None, int | None, str], Value] = {}
        numbers = [read.record.document_number for read in self._all()]
        numbers += [copy.number for copy in self.snapshot.copies]
        numbers.append(invoice.po_reference)
        self.numbers = {number for number in numbers if number}

    def _order_line_ids(self) -> list[UUID]:
        return [line.id for line in self.snapshot.order.lines] if self.snapshot.order else []

    def _document(self, table: type[Any], document_id: UUID) -> _Read | None:
        record = self.db.scalar(select(table).where(table.document_id == document_id))
        return _read(self.db, record) if record else None

    def _all(self) -> Iterator[_Read]:
        yield self.invoice
        if self.order:
            yield self.order
        yield from self.receipts.values()
        yield from (read for _, read in self.earlier)

    # ---- One reason ----

    def add(self, stored: Discrepancy) -> None:
        reason = RuleReason(
            id=f"R{len(self.reasons) + 1}", outcome=stored.outcome, rule=stored.rule_id,
            code=stored.code, line=stored.line, sentence=masked(stored.sentence, self.numbers),
            difference=None if stored.difference is None else f"{stored.difference:f}",
            limits=stored.limits,
        )  # fmt: skip
        self.reasons.append(reason)
        if reason.code == "value_needed" or reason.rule == "TRUST_GATE":
            self._doubted(reason, stored.values)
        elif reason.rule == "EXTRA_CHARGE":
            self._charge(reason, stored.values)
        else:
            needs = _NEEDS.get(reason.code or "") or _NEEDS.get(reason.rule or "") or _Needs()
            self._headers(reason, needs, stored.values)
            self._lines(reason, needs, stored.values)
        self._say_what_is_missing(reason)

    def _headers(self, reason: RuleReason, needs: _Needs, values: Mapping[str, Any]) -> None:
        whose: dict[str, list[_Read | None]] = {
            "invoice": [self.invoice], "purchase_order": [self.order],
            "goods_receipt": [*self.receipts.values()], "copy": [],
        }  # fmt: skip
        if "copy" in needs.header and values.get("document_id"):
            whose["copy"] = [self._document(Invoice, UUID(values["document_id"]))]
        if reason.code == "tax_rate_not_ordered":
            row = self._invoice_row(reason.line)
            if row and row.cells["tax_rate"].value:
                return  # the line has its own rate, so the invoice's isn't what was compared
        for kind, names in needs.header.items():
            for read in filter(None, whose[kind]):
                for name in names:
                    self._value(reason, read, None, name)

    def _lines(self, reason: RuleReason, needs: _Needs, values: Mapping[str, Any]) -> None:
        if reason.rule == "TOTALS" and reason.line is None:
            # Only a wrong subtotal is about the rows.
            if "subtotal" in values:
                self._every(reason, self.invoice, needs.line["invoice"])
            return
        if names := needs.line.get("every_invoice_line"):
            self._every(reason, self.invoice, names)
        if (names := needs.line.get("every_order_line")) and self.order:
            self._every(reason, self.order, names)
        if names := needs.line.get("named_document"):
            for read in self._all():
                if read is not self.invoice and _names(reason.sentence, read):
                    self._every(reason, read, names)
        row = self._invoice_row(reason.line)
        if row is None:
            return
        for name in needs.line.get("invoice", ()):
            self._value(reason, self.invoice, row, name)
        billed = next(line for line in self.snapshot.lines if line.position == reason.line)
        order = self.snapshot.order
        target = order_line_of(billed, order) if order else None
        if order is None or target is None:
            return
        if self.order and (ordered := self._row(self.order, self.positions.get(target.id))):
            for name in needs.line.get("purchase_order", ()):
                self._value(reason, self.order, ordered, name)
        for receipt in self.snapshot.receipts:
            arrived = self.receipts.get(receipt.document_id)
            for line in receipt.lines:
                if arrived and order_line_of(line, order) == target:
                    for name in needs.line.get("goods_receipt", ()):
                        self._value(reason, arrived, self._row(arrived, line.position), name)
        for earlier, read in self.earlier:
            rows = [r for r in read.rows if r.kind == "line"]
            for billed_before, row in zip(earlier.lines, rows, strict=True):
                if order_line_of(billed_before, order) == target:
                    for name in needs.line.get("earlier", ()):
                        self._value(reason, read, row, name)

    def _every(self, reason: RuleReason, read: _Read, names: Iterable[str]) -> None:
        for row in read.rows:
            if row.kind == "line":
                for name in names:
                    self._value(reason, read, row, name)

    def _invoice_row(self, position: int | None) -> CurrentRow | None:
        """By the position in `invoice_lines`, as the rules count."""
        if position is None:
            return None
        invoice_id = self.run.invoice_id
        row_id = self.db.scalar(
            select(InvoiceLine.extracted_line_id).where(
                InvoiceLine.invoice_id == invoice_id, InvoiceLine.position == position
            )
        )
        return next((row for row in self.invoice.rows if row.id == row_id), None)

    @staticmethod
    def _row(read: _Read, position: int | None) -> CurrentRow | None:
        """Lines stand before the charges, so a line's position is the same everywhere."""
        return next(
            (row for row in read.rows if row.kind == "line" and row.position == position), None
        )

    def _charge(self, reason: RuleReason, values: Mapping[str, Any]) -> None:
        wanted = values.get("charge"), values.get("amount")
        for row in self.invoice.rows:
            cells = row.cells
            if row.kind != "charge" or cells["description"].value != wanted[0]:
                continue
            if records.same_value("money", cells["amount"].value, wanted[1]):
                self._value(reason, self.invoice, row, "description")
                self._value(reason, self.invoice, row, "amount")

    def _doubted(self, reason: RuleReason, values: Mapping[str, Any]) -> None:
        """What a person must check. The sentence names the document, and `values` the fields."""
        names = [name.strip().replace(" ", "_") for name in (values.get("fields") or "").split(",")]
        if pages := values.get("pages"):
            read = next((r for r in self._all() if _names(reason.sentence, r)), None)
            where = f" of {read.what}" if read else ""
            self._miss("page", f"What is on page {pages}{where}, which couldn't be read")
            return
        reads = [r for r in self._all() if r is not self.invoice and _names(reason.sentence, r)]
        for read in reads or [self.invoice]:
            own_row = self._invoice_row(reason.line) if read is self.invoice else None
            for name in filter(None, names):
                places: list[CurrentRow | None] = [own_row]
                if name not in read.header and own_row is None:
                    places = [row for row in read.rows if name in row.cells]
                for row in places:
                    cells = row.cells if row else read.header
                    current = cells.get(name)
                    if current is None or (current.is_sure and not current.needs_check):
                        continue
                    self._value(reason, read, row, name)
                    line = f", line {row.position}" if row else ""
                    self._miss(
                        "value", f"A certain {words(name)} on {read.what}{line}: a person must"
                        " check it",
                    )  # fmt: skip

    def _say_what_is_missing(self, reason: RuleReason) -> None:
        number = self.snapshot.po_reference
        if reason.code == "awaiting_receipt":
            order = self.snapshot.order
            on = f" on order {order.number}" if order else ""
            self._miss("receipt", f"The goods receipt for line {reason.line}{on}")
        elif reason.code == "awaiting_classification":
            what = f"No order {number} was found" if number else "The invoice names no order"
            self._miss("order", f"The purchase order. {what}")
        elif reason.code == "several_orders":
            self._miss("order", f"Which of the orders with the number {number} is the right one")
        elif reason.code == "vendor_unconfirmed":
            self._miss("vendor", "A person's confirmation of the vendor")
        elif reason.code == "vendor_unknown":
            self._miss("vendor", "The vendor of the order or of a receipt: a person must link it")
        elif reason.code == "no_lines":
            self._miss("lines", "The lines of the invoice. None was read")

    def _miss(self, code: Any, text: str) -> None:
        found = Missing(code=code, text=masked(text, self.numbers))
        if found not in self.missing:
            self.missing.append(found)

    # ---- One value ----

    def _value(self, reason: RuleReason, read: _Read, row: CurrentRow | None, name: str) -> None:
        cells = row.cells if row else read.header
        current = cells.get(name)
        if current is None or (current.raw_text is None and current.value is None):
            return  # it isn't printed
        key = (read.record.document_id, row.kind if row else None, row.position if row else None,
               name)  # fmt: skip
        if known := self._values.get(key):
            if reason.id not in known.about:
                self._values[key] = known.model_copy(update={"about": [*known.about, reason.id]})
            return
        if len(self._values) >= MAX_VALUES:
            return
        spec = SPECS[read.doc_type]
        kind = (spec.line if row else spec.header).get(name, "text")
        currency = read.header.get("currency")
        self._values[key] = Value(
            id=f"E{len(self._values) + 1}", about=[reason.id],
            document_id=read.record.document_id, document_type=read.doc_type,
            number=masked(read.record.document_number, self.numbers)
            if read.record.document_number else None,
            page=current.page, line=row.position if row else None,
            line_kind=("charge" if row.kind == "charge" else "line") if row else None,
            name=name, kind=kind, text=self._shown(kind, current.raw_text, current),
            value=self._shown(kind, current.value if current.is_sure else None, current),
            currency=currency.value if currency else None, is_certain=current.is_sure,
            changed_by_person=records.is_changed(kind, current),
        )  # fmt: skip

    def _shown(self, kind: str, text: str | None, current: Current) -> str | None:
        if text is None:
            return None
        if kind == "gstin":  # also one that isn't valid, which no pattern would find
            return "[GSTIN]"
        if (kind in NUMERIC or kind == "date") and current.read_value is not None:
            return text
        return masked(" ".join(text.split()), self.numbers)

    def draft(self) -> Draft:
        topics: dict[str, list[str]] = {}
        without: list[str] = []
        for reason in self.reasons:
            topic = topic_of(reason.rule, reason.code)
            if topic and QUESTIONS[topic]:
                topics.setdefault(topic, []).append(reason.id)
            elif (about := reason.rule or reason.code or "") not in without:
                without.append(about)
        confirmed = self.snapshot.vendor_id if self.snapshot.vendor_confirmed else None
        return Draft(
            self.reasons, list(self._values.values()), self.missing, topics, without, confirmed,
            day_of(self.run),
        )  # fmt: skip


def _names(sentence: str, read: _Read) -> bool:
    number = read.record.document_number
    if not number:
        return False
    kind = {"purchase_order": "order", "goods_receipt": "receipt"}.get(read.doc_type, "invoice")
    return re.search(rf"\b{kind} {re.escape(number)}(?![\w/-])", sentence) is not None


_LABELS = {
    "qty": "quantity", "received_qty": "received quantity", "rejected_qty": "rejected quantity",
    "accepted_qty": "accepted quantity", "vendor_name": "supplier", "vendor_gstin":
    "supplier's GSTIN", "buyer_gstin": "buyer's GSTIN", "buyer_name": "buyer",
    "po_reference": "order number", "tax_total": "total tax", "cgst": "CGST", "sgst": "SGST",
    "igst": "IGST", "cgst_rate": "CGST rate", "sgst_rate": "SGST rate", "igst_rate": "IGST rate",
    "tax_rate": "GST rate",
}  # fmt: skip


def words(name: str) -> str:
    return _LABELS.get(name, name.replace("_", " "))


def gather(db: Session, invoice: Invoice, run: ReconciliationRun) -> Draft:
    """From the database only. Raises ResultChanged."""
    collector = _Collector(db, invoice, run)
    for reason in runs.reasons_of(db, run.id):
        collector.add(reason)
    return collector.draft()


Find = Callable[[str, UUID | None, date], Sections]


def with_policies(draft: Draft, find: Find) -> Pack:
    """`find`: the search in the policies, for a question, a vendor and a day."""
    found: dict[tuple[UUID, int, str], PolicyText] = {}
    missing, keyword_only = list(draft.missing), False
    without = list(draft.no_policy_for)
    for topic, about in draft.topics.items():
        question = QUESTIONS[topic]
        assert question is not None  # noqa: S101 - gather() leaves the others out
        answer = find(question, draft.vendor_id, draft.on)
        keyword_only |= answer.keyword_only
        if not answer.sections:
            without.append(topic)
        for section in answer.sections[:SECTIONS_PER_QUESTION]:
            place = (section.document_id, section.page_no, section.heading)
            known = found.get(place)
            ids = [*known.about, *about] if known else about
            found[place] = PolicyText(
                id=known.id if known else f"P{len(found) + 1}", about=list(dict.fromkeys(ids)),
                policy_id=section.document_id, title=masked(section.title),
                version=section.version, page=section.page_no, heading=masked(section.heading),
                text=masked(section.text), for_vendor=section.vendor_id is not None,
            )  # fmt: skip
    for topic in without:
        about_ = topic.replace("_", " ").lower().replace("gst", "GST")
        missing.append(Missing(code="policy", text=f"A policy section about this: {about_}"))
    return Pack(
        reasons=draft.reasons, values=draft.values, policies=list(found.values()),
        missing=missing, keyword_only=keyword_only,
    )  # fmt: skip
