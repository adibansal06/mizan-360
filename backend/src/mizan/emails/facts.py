"""What an email to the vendor is about. All of it is code, from the stored result.

Nothing that a supplier wrote freely gets in here, so it can't reach the AI or the email: the item's
description comes from our order, a charge is named with a word of ours, and a number or a unit only
passes if it looks like one.
"""

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from mizan import records
from mizan.emails.states import Request
from mizan.investigation.deciding import says_approved
from mizan.models import (
    Discrepancy,
    Document,
    Invoice,
    LineResultRow,
    PoLine,
    ReconciliationRun,
    Vendor,
)
from mizan.reconciliation import runs
from mizan.reconciliation.engine import InvoiceLineIn, ReconInput, money, plain


class AskFirst(StrEnum):
    """What our own team must do, and not the vendor (the vendor communication SOP, section 3)."""

    CONFIRM_VENDOR = "confirm_vendor"
    FIND_ORDER = "find_order"
    FIND_RECEIPT = "find_receipt"
    CHECK_VENDOR_OF_ORDER = "check_vendor_of_order"
    CHECK_DOCUMENT = "check_document"
    CHECK_LINES = "check_lines"


class Before(StrEnum):
    """Worth a question to a colleague before writing. It stops nothing."""

    COUNT_CONFIRMED = "count_confirmed"  # has the warehouse confirmed its count?
    AGREED_LATER = "agreed_later"  # was the price or the charge agreed after the order?


class _Fact(BaseModel):
    model_config = ConfigDict(frozen=True)


class Row(_Fact):
    label: str
    value: str


class Problem(_Fact):
    rule: str  # of the policy, or a code for a situation without a rule
    line: int | None
    topic: str  # a few words of ours, for the subject
    item: str | None  # as our order describes it
    rows: list[Row]


class About(_Fact):
    vendor: str | None
    invoice: str
    order: str | None
    receipts: list[str]
    problems: list[Problem]


class Advice(_Fact):
    """`about` is null if no email should be written now."""

    about: About | None
    proposed: Request | None
    ask_first: list[AskFirst]  # also beside an email, for the reasons that the vendor can't solve
    before: list[Before]


# ---- The table, after sections 2, 3 and 4 of the SOP ----

# Whatever else is wrong: without these an email would go to nobody, or be about the wrong order.
_STOPS = {
    "vendor_unconfirmed": AskFirst.CONFIRM_VENDOR,
    "several_orders": AskFirst.FIND_ORDER,
    "order_not_found": AskFirst.FIND_ORDER,
}
_OURS = {
    "awaiting_receipt": AskFirst.FIND_RECEIPT,
    "receipt_unclear": AskFirst.FIND_RECEIPT,
    "vendor_unknown": AskFirst.CHECK_VENDOR_OF_ORDER,
    "vendor_po_mismatch": AskFirst.CHECK_VENDOR_OF_ORDER,
    "line_unpaired": AskFirst.CHECK_LINES,
    "line_ambiguous": AskFirst.CHECK_LINES,
    "line_conflict": AskFirst.CHECK_LINES,
    "line_split": AskFirst.CHECK_LINES,
    "goods_or_service_unknown": AskFirst.CHECK_LINES,
    "earlier_invoice_unclear": AskFirst.CHECK_DOCUMENT,
    "no_lines": AskFirst.CHECK_DOCUMENT,
    "to_check": AskFirst.CHECK_DOCUMENT,
}
# "A clarification, when we don't yet know what is right; a revised invoice, when the invoice itself
# must be corrected." A credit note is for a vendor who prefers it, so code never proposes one.
_PROPOSED = {
    "PRICE_VARIANCE": Request.CORRECTED_INVOICE,
    "QTY_VS_RECEIVED": Request.CORRECTED_INVOICE,
    "QTY_VS_ORDERED": Request.CORRECTED_INVOICE,
    "LINE_ARITHMETIC": Request.CORRECTED_INVOICE,
    "TOTALS": Request.CORRECTED_INVOICE,
    "GST_RATE": Request.CORRECTED_INVOICE,
    "GST_HEAD": Request.CORRECTED_INVOICE,
    "GSTIN_VALID": Request.CORRECTED_INVOICE,
    "BUYER": Request.CORRECTED_INVOICE,
    "CURRENCY": Request.CORRECTED_INVOICE,
    "quantity_not_positive": Request.CORRECTED_INVOICE,
    "UNIT": Request.EXPLAIN,
    "EXTRA_CHARGE": Request.EXPLAIN,
    "DUPLICATE_HARD": Request.EXPLAIN,
    "DUPLICATE_SOFT": Request.EXPLAIN,
    "missing_value": Request.EXPLAIN,
    "no_order_number": Request.EXPLAIN,
}
_BEFORE = {
    "QTY_VS_RECEIVED": Before.COUNT_CONFIRMED,
    "PRICE_VARIANCE": Before.AGREED_LATER,
    "EXTRA_CHARGE": Before.AGREED_LATER,
}


# ---- What may be repeated ----

_NUMBER_PART = re.compile(r"[A-Za-z0-9][A-Za-z0-9/._#-]*")
_CHARGES = ("freight", "packing", "delivery", "transport", "handling", "insurance", "loading",
            "courier", "cartage", "installation")  # fmt: skip


def document_number(text: str | None) -> str | None:
    """Null unless it looks like a document's number: a supplier could print a sentence there."""
    parts = (text or "").split()
    number = " ".join(parts)
    words = [part for part in parts if not re.search(r"\d", part)]
    is_number = (
        0 < len(number) <= 30 and len(parts) <= 4 and len(words) <= 1
        and len(words) < len(parts) and all(len(word) <= 5 for word in words)
        and all(_NUMBER_PART.fullmatch(part) for part in parts)
        and not says_approved(number.casefold())
    )  # fmt: skip
    return number if is_number else None


def _unit(text: str | None) -> str:
    return text if text and re.fullmatch(r"[A-Za-z]{1,8}\.?", text) else "another unit"


def _charge(text: str | None) -> str:
    lower = (text or "").casefold()
    return next((f"{word.title()} charge" for word in _CHARGES if word in lower), "Extra charge")


def _one_line(text: str, longest: int) -> str:
    return " ".join(text.split())[:longest].strip()


def _day(day: date) -> str:
    return f"{day.day} {day:%b} {day.year}"


# ---- The rows for each rule ----


class _Skip(Exception):
    """This reason can't be put to the vendor. A person must look at it first."""


@dataclass
class _Case:
    snapshot: ReconInput
    lines: Mapping[int, LineResultRow]
    header: Mapping[str, records.Current]

    def money(self, value: str | Decimal | None) -> str:
        if value is None:
            raise _Skip
        return money(Decimal(value), self.snapshot.currency)

    def line(self, reason: Discrepancy) -> InvoiceLineIn:
        return next(line for line in self.snapshot.lines if line.position == reason.line)

    @property
    def order(self) -> str:
        return f"purchase order {self.snapshot.order.number}" if self.snapshot.order else "-"

    def receipts(self, line: int | None) -> list[str]:
        row = self.lines.get(line or 0)
        return [each["number"] for each in (row.receipts if row else []) if each["number"]]


Rows = list[tuple[str, str]]


def _price(case: _Case, reason: Discrepancy) -> Rows:
    return [
        ("Unit price on the invoice", case.money(reason.values["invoice"])),
        (f"Unit price on {case.order}", case.money(reason.values["order"])),
        ("Difference for each unit", case.money(reason.difference)),
    ]


def _quantity(case: _Case, reason: Discrepancy) -> Rows:
    values = {name: Decimal(value) for name, value in reason.values.items()}
    rows = [("Quantity on this invoice", plain(values["invoiced"]))]
    if values["invoiced_before"]:
        numbers = [document_number(each.number) for each in case.snapshot.earlier]
        named = f" ({', '.join(sorted(filter(None, numbers)))})" if all(numbers) else ""
        rows.append((f"Quantity on earlier invoices{named}", plain(values["invoiced_before"])))
    if reason.rule_id == "QTY_VS_ORDERED":
        where, more = f"Quantity on {case.order}", "Invoiced more than ordered"
    else:
        receipts = case.receipts(reason.line)
        label = "goods receipt" if len(receipts) == 1 else "goods receipts"
        where = f"Quantity accepted on {label} {', '.join(receipts)}".strip()
        more = "Invoiced more than accepted"
    assert reason.difference is not None  # noqa: S101 - these rules always have one
    return [*rows, (where, plain(values["available"])), (more, plain(reason.difference))]


def _arithmetic(case: _Case, reason: Discrepancy) -> Rows:
    line = case.line(reason)
    if line.qty is None:
        raise _Skip
    discount = abs(line.discount or Decimal(0))
    return [
        ("Quantity on the invoice", plain(line.qty)),
        ("Unit price on the invoice", case.money(line.unit_price)),
        *([("Discount on the invoice", case.money(discount))] if discount else []),
        ("This gives", case.money(reason.values["calculated"])),
        ("Amount on the invoice", case.money(reason.values["amount"])),
        ("Difference", case.money(reason.difference)),
    ]


_PRINTED_TOTALS = {
    "subtotal": ("The lines add up to", "Subtotal on the invoice"),
    "tax_total": ("CGST, SGST and IGST add up to", "Total tax on the invoice"),
    "tax": ("Tax at the rate on the invoice", "Tax on the invoice"),
    "grand_total": ("These add up to", "Grand total on the invoice"),
}


def _totals(case: _Case, reason: Discrepancy) -> Rows:
    printed, values = case.snapshot.printed, reason.values
    if "round_off" in values:
        return [("Round-off on the invoice", case.money(values["round_off"]))]
    name = next((name for name in _PRINTED_TOTALS if name in values), None)
    if name is None:
        raise _Skip
    rows = []
    if name == "grand_total":
        each = [printed.cgst, printed.sgst, printed.igst]
        tax = printed.tax_total
        if tax is None:
            tax = sum((amount for amount in each if amount is not None), Decimal(0))
        rows = [("Subtotal on the invoice", case.money(printed.subtotal)),
                ("Tax on the invoice", case.money(tax))]  # fmt: skip
        if printed.round_off:
            rows.append(("Round-off on the invoice", case.money(printed.round_off)))
    right, wrong = _PRINTED_TOTALS[name]
    return [
        *rows,
        (right, case.money(values["calculated"])),
        (wrong, case.money(values[name])),
        ("Difference", case.money(reason.difference)),
    ]


def _extra_charge(case: _Case, reason: Discrepancy) -> Rows:
    name, amount = _charge(reason.values["charge"]), reason.values["amount"]
    return [
        (f"{name} on the invoice", case.money(amount)),
        (f"{name} on {case.order}", "not on any line"),
    ]


def _rate(value: str | Decimal | None) -> str:
    return f"{plain(Decimal(value or 0))}%"


def _gst_rate(case: _Case, reason: Discrepancy) -> Rows:
    values, printed = reason.values, case.snapshot.printed
    if reason.code == "tax_rate_not_ordered":
        rows = [("GST rate on the invoice", _rate(values["invoice"])),
                (f"GST rate on {case.order}", _rate(values["order"]))]  # fmt: skip
        if reason.difference is not None:
            rows.append(("Difference in tax", case.money(reason.difference)))
        return rows
    if reason.code == "tax_rate_mismatch":
        return [("GST rate on this line", _rate(values["line"])),
                ("GST rate for the whole invoice", _rate(values["invoice"]))]  # fmt: skip
    if "rate" in values:
        return [("GST rate on the invoice", f"{_rate(values['rate'])}, not a GST rate we know")]
    return [("CGST rate on the invoice", _rate(printed.cgst_rate)),
            ("SGST rate on the invoice", _rate(printed.sgst_rate))]  # fmt: skip


def _gst_head(case: _Case, reason: Discrepancy) -> Rows:
    printed, values = case.snapshot.printed, reason.values
    taxes = {"CGST": printed.cgst, "SGST": printed.sgst, "IGST": printed.igst}
    within = values["supplier_state"] == values["place_of_supply"]
    return [
        ("Tax on the invoice", " and ".join(name for name, tax in taxes.items() if tax)),
        ("Kind of supply", "within one state" if within else "between two states"),
        ("Tax for this kind of supply", "CGST and SGST" if within else "IGST"),
    ]


def _duplicate(case: _Case, reason: Discrepancy) -> Rows:
    values, ours = reason.values, case.snapshot
    number = document_number(values["number"])
    if number is None:
        raise _Skip
    rows = [("Earlier invoice", number)]
    if values["date"]:
        rows.append(("Date of the earlier invoice", _day(date.fromisoformat(values["date"]))))
    if values["amount"]:
        rows.append(("Total of the earlier invoice", case.money(values["amount"])))
    if ours.document_date:
        rows.append(("Date of this invoice", _day(ours.document_date)))
    if ours.printed.grand_total is not None:
        rows.append(("Total of this invoice", case.money(ours.printed.grand_total)))
    return rows


def _currency(case: _Case, reason: Discrepancy) -> Rows:
    return [("Currency on the invoice", _unit(reason.values["invoice"])),
            (f"Currency on {case.order}", _unit(reason.values["order"]))]  # fmt: skip


def _units(case: _Case, reason: Discrepancy) -> Rows:
    return [("Unit on the invoice", _unit(reason.values["invoice"])),
            (f"Unit on {case.order}", _unit(reason.values["order"]))]  # fmt: skip


def _missing_value(case: _Case, reason: Discrepancy) -> Rows:
    rows = []
    for name in _fields(reason):
        said = "missing or not clear on the invoice"
        raw = case.header[name].raw_text if name == "document_date" else None
        if raw and re.fullmatch(r"\d{1,4}[/. -]\d{1,2}[/. -]\d{1,4}", raw.strip()):
            said = f"printed as {raw.strip()}, which can be read as more than one date"
        rows.append((_FIELDS.get(name, name.replace("_", " ").capitalize()), said))
    return rows


_FIELDS = {
    "document_date": "Invoice date", "po_reference": "Purchase order number",
    "vendor_gstin": "Your GSTIN", "buyer_gstin": "Our GSTIN", "qty": "Quantity",
    "place_of_supply": "Place of supply", "tax_rate": "GST rate",
    "cgst_rate": "CGST rate", "sgst_rate": "SGST rate", "igst_rate": "IGST rate",
    "cgst": "CGST", "sgst": "SGST", "igst": "IGST",
}  # fmt: skip

# For each: a few words for the subject, and the rows.
_ROWS: dict[str, tuple[str, Callable[[_Case, Discrepancy], Rows]]] = {
    "PRICE_VARIANCE": ("unit price", _price),
    "QTY_VS_RECEIVED": ("quantity", _quantity),
    "QTY_VS_ORDERED": ("quantity", _quantity),
    "LINE_ARITHMETIC": ("amount", _arithmetic),
    "TOTALS": ("totals", _totals),
    "EXTRA_CHARGE": ("extra charge", _extra_charge),
    "GST_RATE": ("GST rate", _gst_rate),
    "GST_HEAD": ("kind of GST", _gst_head),
    "GSTIN_VALID": ("GSTIN", lambda *_: [("Your GSTIN on the invoice", "not a valid GSTIN")]),
    "BUYER": (
        "buyer",
        lambda case, _: [("Buyer's GSTIN on the invoice", f"not the company on {case.order}")],
    ),
    "CURRENCY": ("currency", _currency),
    "UNIT": ("unit", _units),
    "DUPLICATE_HARD": ("possible duplicate", _duplicate),
    "DUPLICATE_SOFT": ("possible duplicate", _duplicate),
    "missing_value": ("missing information", _missing_value),
    "no_order_number": (
        "purchase order number",
        lambda *_: [("Purchase order number", "not on the invoice")],
    ),
    "quantity_not_positive": (
        "quantity",
        lambda case, reason: [
            ("Quantity on the invoice", plain(case.line(reason).qty or Decimal(0)))
        ],
    ),
}


# ---- Which kind a reason is ----


def _fields(reason: Discrepancy) -> list[str]:
    names = (reason.values.get("fields") or "").split(",")
    return [name.strip().replace(" ", "_") for name in names if name.strip()]


def _is_missing(case: _Case, reason: Discrepancy) -> bool:
    """Are these values missing or unclear on the invoice itself? A value that was read, but isn't
    certain, or one on our own documents, is first checked by a person."""
    snapshot = case.snapshot
    places = ("the invoice", f"invoice {snapshot.number}")
    if not any(re.search(rf" on {re.escape(p)} (?:must|is|are) ", reason.sentence) for p in places):
        return False
    whose: list[object] = [snapshot, snapshot.printed]
    if reason.line is not None:
        whose = [case.line(reason)]
    names = _fields(reason)
    return bool(names) and "document_number" not in names and all(
        any(hasattr(one, name) for one in whose)
        and all(getattr(one, name, None) is None for one in whose)
        for name in names
    )  # fmt: skip


def _kind(case: _Case, reason: Discrepancy) -> str:
    """A name in one of the tables above."""
    if reason.rule_id == "TRUST_GATE" or reason.code == "value_needed":
        return "missing_value" if _is_missing(case, reason) else "to_check"
    if reason.code == "awaiting_classification":
        return "order_not_found" if case.snapshot.po_reference else "no_order_number"
    for name in (reason.code, reason.rule_id):
        if name in _STOPS or name in _OURS or name in _PROPOSED:
            return str(name)
    return "to_check"


# ---- All together ----


def advise(db: Session, invoice: Invoice, run: ReconciliationRun) -> Advice:
    """From this stored result, which must be the newest one."""
    snapshot = ReconInput.model_validate(run.snapshot)
    header = records.values_of(db, invoice.run_id).header
    lines = {row.line: row for row in runs.lines_of(db, run.id)}
    case = _Case(snapshot, lines, header)
    ask_first: list[AskFirst] = []
    before: list[Before] = []
    problems: list[Problem] = []
    vendor = db.scalar(
        select(Vendor)
        .join(Document, Document.vendor_id == Vendor.id)
        .where(Document.id == invoice.document_id)
    )
    reasons = [r for r in runs.reasons_of(db, run.id) if r.outcome != "MATCHED_WITHIN_TOLERANCE"]
    if not reasons:
        return Advice(about=None, proposed=None, ask_first=[], before=[])
    stops = []
    if vendor is None or vendor.status != "confirmed":
        stops.append(AskFirst.CONFIRM_VENDOR)
    number = document_number(snapshot.number)
    if number is None:
        stops.append(AskFirst.CHECK_DOCUMENT)
    items = _items(db, lines)
    said: set[tuple[int | None, str]] = set()
    requests = []
    for reason in reasons:
        kind = _kind(case, reason)
        if kind in _STOPS:
            stops.append(_STOPS[kind])
            continue
        try:
            if kind in _OURS:
                raise _Skip
            topic, make = _ROWS[kind]
            rows = make(case, reason)
        except _Skip:
            ask_first.append(_OURS.get(kind, AskFirst.CHECK_DOCUMENT))
            continue
        if kind == "missing_value":  # two rules can need the same value
            rows = [row for row in rows if (reason.line, row[0]) not in said]
            said |= {(reason.line, row[0]) for row in rows}
            if not rows:
                continue
        requests.append(_PROPOSED[kind])
        before += [_BEFORE[kind]] if kind in _BEFORE else []
        problems.append(
            Problem(
                rule=kind, line=reason.line, topic=topic, item=items.get(reason.line or 0),
                rows=[Row(label=label, value=value) for label, value in rows],
            )
        )  # fmt: skip
    ask_first = list(dict.fromkeys([*stops, *ask_first]))
    if stops or not problems or number is None or vendor is None:
        return Advice(about=None, proposed=None, ask_first=ask_first, before=[])
    concerned = {problem.line for problem in problems}
    receipts = [n for line in lines if line in concerned or None in concerned
                for n in case.receipts(line)]  # fmt: skip
    about = About(
        vendor=_name(vendor.name), invoice=number,
        order=snapshot.order.number if snapshot.order else None,
        receipts=list(dict.fromkeys(receipts)), problems=problems,
    )  # fmt: skip
    corrected = Request.CORRECTED_INVOICE
    return Advice(
        about=about, proposed=corrected if corrected in requests else Request.EXPLAIN,
        ask_first=ask_first, before=list(dict.fromkeys(before)),
    )  # fmt: skip


def _items(db: Session, lines: Mapping[int, LineResultRow]) -> dict[int, str]:
    """The invoice's line -> how our order describes the item."""
    ids: Sequence[UUID] = [row.po_line_id for row in lines.values() if row.po_line_id]
    ordered = {row.id: row for row in db.scalars(select(PoLine).where(PoLine.id.in_(ids)))}
    found = {}
    for number, line in lines.items():
        row: Any = ordered.get(line.po_line_id) if line.po_line_id else None
        if row is None:
            continue
        name = _one_line(row.description or "", 120)
        code = f"item code {_one_line(row.item_code, 40)}" if row.item_code else ""
        if name or code:
            found[number] = f"{name} ({code})" if name and code else name or code
    return found


def _name(name: str | None) -> str | None:
    """A Finance Manager has confirmed it, but it was first read from a document."""
    shown = _one_line(name or "", 200)
    return shown if 0 < len(shown) <= 80 and not says_approved(shown.casefold()) else None
