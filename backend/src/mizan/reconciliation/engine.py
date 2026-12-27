"""The matching rules: docs/RECONCILIATION_POLICY.md, sections 2 and 3.

`reconcile()` is a pure function. It has no database and no clock, so a stored snapshot always
gives the same result again. It contains no limit: every one comes from the client's policy, and a
missing one is an error. Raise VERSION when a change here could change a result.
"""

from collections import Counter
from collections.abc import Iterable, Sequence
from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field

VERSION = "2"

Outcome = Literal[
    "MATCHED", "MATCHED_WITHIN_TOLERANCE", "NEEDS_REVIEW", "INCOMPLETE", "MISMATCH", "HOLD"
]
Mode = Literal["three_way", "two_way"]

WORST_FIRST: tuple[Outcome, ...] = (
    "HOLD", "MISMATCH", "INCOMPLETE", "NEEDS_REVIEW", "MATCHED_WITHIN_TOLERANCE", "MATCHED",
)  # fmt: skip

# Checks of the policy that don't exist yet (Day 5). They go into every snapshot, and while there is
# one, nothing can be MATCHED: a duplicate, for example, would look ready to clear.
NOT_BUILT = (
    "LINE_ARITHMETIC", "TOTALS", "EXTRA_CHARGE", "GST_RATE", "GST_HEAD", "GSTIN_VALID",
    "CURRENCY", "UNIT", "DUPLICATE_HARD", "DUPLICATE_SOFT",
)  # fmt: skip
# The same list in version 1, whose snapshots don't hold it. Never change it.
_NOT_BUILT_IN_1 = (
    "LINE_ARITHMETIC", "TOTALS", "EXTRA_CHARGE", "GST_RATE", "GST_HEAD", "GSTIN_VALID",
    "VENDOR_CONSISTENCY", "CURRENCY", "UNIT", "DUPLICATE_HARD", "DUPLICATE_SOFT",
)  # fmt: skip
# As in frontend/src/words.ts (a test compares them).
_IN_WORDS = {
    "LINE_ARITHMETIC": "quantity times price on each line",
    "TOTALS": "totals",
    "EXTRA_CHARGE": "extra charges such as freight",
    "GST_RATE": "GST rates",
    "GST_HEAD": "the right kind of GST (CGST and SGST, or IGST)",
    "GSTIN_VALID": "the supplier's GSTIN",
    "CURRENCY": "currency",
    "UNIT": "units",
    "DUPLICATE_HARD": "the same invoice sent twice",
    "DUPLICATE_SOFT": "possible duplicates",
}
_NEED_AN_ORDER = ("PRICE_VARIANCE", "QTY_VS_RECEIVED", "QTY_VS_ORDERED")


# ---- The policy ----


def _only_text(value: Any) -> Any:
    """A limit is stored as text. A JSON number could already have lost digits."""
    if not isinstance(value, str | Decimal):
        raise ValueError("must be a number written as text")
    return value


Limit = Annotated[Decimal, BeforeValidator(_only_text), Field(ge=0, allow_inf_nan=False)]


class RuleConfig(BaseModel):
    """One version of a client's policy. Nothing here has a default."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    price_pct: Limit  # per cent of the order's price
    price_abs: Limit  # rupees for each unit
    line_abs: Limit
    total_abs: Limit
    qty_tol: Limit
    dup_amount_pct: Limit
    dup_days: Limit


# ---- The snapshot: everything a result depends on, apart from the policy ----


class _Input(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Billed(_Input):
    """A row to pair with a line of the order. `item_code` is null unless it was verified."""

    item_code: str | None = None
    po_line: str | None = None  # only if the document says that this is the order's line number
    qty: Decimal | None = None
    unchecked: list[str] = []  # critical fields that nobody has verified


class InvoiceLineIn(Billed):
    id: UUID
    position: int
    unit_price: Decimal | None


class OrderLineIn(Billed):
    id: UUID
    position: int
    line_no: str | None
    unit_price: Decimal | None
    receipt_required: bool | None  # goods: yes, service: no, null: not known


class ReceiptLineIn(_Input):
    position: int
    item_code: str | None
    po_line: str | None = None
    accepted_qty: Decimal | None
    unchecked: list[str] = []


class _Document(_Input):
    number: str | None
    unchecked: list[str] = []
    unreadable_pages: list[int] = []


class OrderIn(_Document):
    document_id: UUID
    vendor_id: UUID | None = None  # null: nobody knows whose it is
    lines: list[OrderLineIn]


class ReceiptIn(_Document):
    document_id: UUID
    vendor_id: UUID | None = None
    lines: list[ReceiptLineIn]


class EarlierInvoice(_Document):
    """An invoice on the same order that comes before this one and isn't rejected."""

    lines: list[Billed]


class ReconInput(_Document):
    """The invoice, and what it is compared with."""

    invoice_id: UUID
    po_reference: str | None
    currency: str | None
    lines: list[InvoiceLineIn]
    vendor_id: UUID | None = None
    vendor_confirmed: bool
    orders_found: int
    order: OrderIn | None  # only if exactly one was found
    receipts: list[ReceiptIn]
    earlier: list[EarlierInvoice]
    not_built: list[str] | None = None  # null: stored by version 1


# ---- The result ----


class Source(_Input):
    document_id: UUID
    number: str | None


class Reason(_Input):
    outcome: Outcome
    rule: str | None = None  # a rule of the policy, or
    code: str | None = None  # a situation that has no rule of its own
    line: int | None = None  # the invoice's line; null: the whole invoice
    version: str = VERSION
    values: dict[str, str | None] = {}
    difference: Decimal | None = None
    limits: dict[str, str] = {}
    sentence: str


class LineResult(_Input):
    line: int
    invoice_line_id: UUID
    po_line_id: UUID | None = None
    po_line: str | None = None  # how the order names it
    mode: Mode | None = None
    outcome: Outcome | None  # null: there is no order to compare with
    ordered: Decimal | None = None
    accepted: Decimal | None = None
    invoiced: Decimal | None  # on this line
    invoiced_before: Decimal | None = None  # on earlier invoices
    order_price: Decimal | None = None
    invoice_price: Decimal | None
    receipts: list[Source] = []


class Result(_Input):
    outcome: Outcome
    reasons: list[Reason]
    lines: list[LineResult]
    not_checked: list[str]


# ---- Numbers and names in sentences ----


def _group(value: Decimal, decimals: int) -> str:
    whole, _, part = f"{abs(value):f}".partition(".")
    part = part.rstrip("0").ljust(decimals, "0")
    head, last = whole[:-3], whole[-3:]
    pairs: list[str] = []
    while head:
        head, pair = head[:-2], head[-2:]
        pairs.insert(0, pair)
    sign = "-" if value < 0 else ""
    return sign + ",".join([*pairs, last]) + (f".{part}" if part else "")


def plain(value: Decimal) -> str:
    return _group(value, 0)


def money(value: Decimal, currency: str | None) -> str:
    sign = {"INR": "₹", None: ""}.get(currency, f"{currency} ")
    return sign + _group(value, 2)


def _names(fields: Iterable[str]) -> str:
    return ", ".join(sorted({field.replace("_", " ") for field in fields}))


def _order_line(line: OrderLineIn) -> str:
    return line.line_no or str(line.position)


# ---- The rules ----


def _same(a: str | None, b: str | None) -> bool:
    """Item codes and line numbers, ignoring case and spaces."""
    return a is not None and b is not None and _code(a) == _code(b)


def _code(text: str) -> str:
    return "".join(text.split()).casefold()


def _pair(line: Billed | ReceiptLineIn, order: OrderIn) -> OrderLineIn | str:
    """The order's line, or a code that says why there is none. The document's own serial numbers
    are never used."""
    if line.po_line is not None:
        named = [row for row in order.lines if _same(row.line_no, line.po_line)]
        if len(named) == 1:
            codes = line.item_code, named[0].item_code
            return "line_conflict" if None not in codes and not _same(*codes) else named[0]
    same_item = [row for row in order.lines if _same(row.item_code, line.item_code)]
    if len(same_item) == 1:
        return same_item[0]
    return "line_ambiguous" if same_item else "line_unpaired"


_UNPAIRED = {
    "line_unpaired": "no line of order {number} has the same item code",
    "line_ambiguous": "more than one line of order {number} has the same item code",
    "line_conflict": "it names a line of order {number} that has another item code",
}


class _Case:
    """One evaluation: the snapshot, the policy and the reasons found so far."""

    def __init__(self, snapshot: ReconInput, config: RuleConfig) -> None:
        self.snapshot, self.config = snapshot, config
        self.reasons: list[Reason] = []

    def add(self, outcome: Outcome, sentence: str, line: int | None = None, **more: Any) -> None:
        whole = f"Line {line}: {sentence}" if line else sentence[:1].upper() + sentence[1:]
        self.reasons.append(Reason(outcome=outcome, line=line, sentence=whole, **more))

    def distrust(self, what: str, fields: Iterable[str], line: int | None = None) -> None:
        """TRUST_GATE: a critical field that is missing, or not verified on the page."""
        if names := _names(fields):
            sentence = f"{names} on {what} must be checked by a person."
            self.add("NEEDS_REVIEW", sentence, line, rule="TRUST_GATE", values={"fields": names})

    def distrust_document(self, what: str, document: _Document, fields: Iterable[str]) -> None:
        self.distrust(what, fields)
        if pages := document.unreadable_pages:
            listed = ", ".join(map(str, sorted(pages)))
            self.add(
                "NEEDS_REVIEW", f"Page {listed} of {what} couldn't be read.", rule="TRUST_GATE",
                values={"pages": listed},
            )  # fmt: skip

    def price(self, line: InvoiceLineIn, target: OrderLineIn, order: OrderIn) -> None:
        if line.unit_price is None or target.unit_price is None:
            return  # reported by the trust gate
        difference = abs(line.unit_price - target.unit_price)
        if not difference:
            return
        config, currency = self.config, self.snapshot.currency
        share = target.unit_price * config.price_pct / 100
        within = difference <= config.price_abs and difference <= share
        shown = [money(v, currency) for v in (line.unit_price, target.unit_price, difference)]
        self.add(
            "MATCHED_WITHIN_TOLERANCE" if within else "MISMATCH",
            f"the invoice price is {shown[0]} and the price on order {order.number} is {shown[1]}."
            f" The difference of {shown[2]} is {'within' if within else 'over'} the limit."
            f" It must be within both {money(config.price_abs, 'INR')} and"
            f" {plain(config.price_pct)}% of the order price ({money(share, currency)}).",
            line.position,
            rule="PRICE_VARIANCE",
            values={"invoice": str(line.unit_price), "order": str(target.unit_price)},
            difference=difference,
            limits={"price_pct": str(config.price_pct), "price_abs": str(config.price_abs)},
        )

    def quantity(
        self, line: InvoiceLineIn, rule: str, here: Decimal, before: Decimal,
        available: Decimal, against: str,
    ) -> None:  # fmt: skip
        excess = here + before - available
        if excess <= 0:
            return
        limit = self.config.qty_tol
        within = excess <= limit
        numbers = sorted(e.number or "no number" for e in self.snapshot.earlier)
        split = (
            f" ({plain(here)} here and {plain(before)} on earlier invoices: {', '.join(numbers)})"
            if before else ""
        )  # fmt: skip
        self.add(
            "MATCHED_WITHIN_TOLERANCE" if within else "MISMATCH",
            f"{plain(here + before)} invoiced{split}, but only {plain(available)} {against}."
            f" The excess of {plain(excess)} is {'within' if within else 'over'} the limit of"
            f" {plain(limit)}.",
            line.position,
            rule=rule,
            values={"invoiced": str(here), "invoiced_before": str(before),
                    "available": str(available)},
            difference=excess,
            limits={"qty_tol": str(limit)},
        )  # fmt: skip


def reconcile(snapshot: ReconInput, config: RuleConfig) -> Result:
    case = _Case(snapshot, config)
    invoice = f"invoice {snapshot.number}" if snapshot.number else "the invoice"
    case.distrust_document(invoice, snapshot, snapshot.unchecked)
    if not snapshot.vendor_confirmed:
        case.add(
            "NEEDS_REVIEW", "The vendor hasn't been confirmed by a person yet.",
            code="vendor_unconfirmed",
        )  # fmt: skip
    if not snapshot.lines:
        case.add("NEEDS_REVIEW", "No line was read from the invoice.", code="no_lines")

    lines = sorted(snapshot.lines, key=lambda line: line.position)
    not_checked = list(_NOT_BUILT_IN_1 if snapshot.not_built is None else snapshot.not_built)
    if snapshot.not_built:
        names = ", ".join(_IN_WORDS.get(rule, rule) for rule in snapshot.not_built)
        case.add(
            "NEEDS_REVIEW",
            f"Mizan can't check everything yet, so a person must look at: {names}.",
            code="checks_not_built",
        )
    if not _same_vendor(case) and "VENDOR_CONSISTENCY" not in not_checked:
        not_checked.append("VENDOR_CONSISTENCY")
    if snapshot.order is None:
        _no_order(case)
        not_checked += _NEED_AN_ORDER
        results = [
            LineResult(
                line=line.position, invoice_line_id=line.id, outcome=None, invoiced=line.qty,
                invoice_price=line.unit_price,
            )
            for line in lines
        ]  # fmt: skip
        for line in lines:
            case.distrust("the invoice", _gaps(line, "qty", "unit_price"), line.position)
    else:
        results = _compare(case, lines, snapshot.order)

    reasons = sorted(
        case.reasons,
        key=lambda r: (WORST_FIRST.index(r.outcome), r.line or 0, r.rule or r.code or "",
                       r.sentence),
    )  # fmt: skip
    outcome = reasons[0].outcome if reasons else "MATCHED"
    return Result(outcome=outcome, reasons=reasons, lines=results, not_checked=not_checked)


def _same_vendor(case: _Case) -> bool:
    """VENDOR_CONSISTENCY. False: it didn't run, because there was nothing sure to compare."""
    snapshot = case.snapshot
    ours, order = snapshot.vendor_id, snapshot.order
    if not snapshot.vendor_confirmed or ours is None or order is None:
        return False
    others = [(f"order {order.number}", order.vendor_id)]
    others += sorted(
        ((f"receipt {r.number or 'without a number'}", r.vendor_id) for r in snapshot.receipts),
        key=lambda pair: (pair[0], str(pair[1])),
    )
    if different := [what for what, vendor in others if vendor not in (ours, None)]:
        names, verb = " and ".join(different), "aren't" if different[1:] else "isn't"
        case.add(
            "MISMATCH", f"{names} {verb} from the vendor of this invoice.",
            rule="VENDOR_CONSISTENCY", code="vendor_po_mismatch", values={"documents": names},
        )  # fmt: skip
    if unknown := " and ".join(what for what, vendor in others if vendor is None):
        case.add(
            "NEEDS_REVIEW", f"The vendor of {unknown} isn't known. A person must link it.",
            rule="VENDOR_CONSISTENCY", code="vendor_unknown", values={"documents": unknown},
        )  # fmt: skip
    return True


def _no_order(case: _Case) -> None:
    number = case.snapshot.po_reference
    if case.snapshot.orders_found:
        case.add(
            "NEEDS_REVIEW",
            f"{case.snapshot.orders_found} orders have the number {number}. A person must choose.",
            code="several_orders",
        )
        return
    what = (
        f"No order with the number {number} was found" if number else "The invoice names no order"
    )
    case.add(
        "HOLD", f"{what}. A person must say whether this invoice is for goods or a service.",
        code="awaiting_classification",
    )  # fmt: skip


def _gaps(line: BaseModel, *needed: str) -> set[str]:
    """Critical fields of a row that aren't verified, or that have no value."""
    missing = {name for name in needed if getattr(line, name) is None}
    return missing | set(getattr(line, "unchecked"))  # noqa: B009 - every row has it


def _compare(case: _Case, lines: Sequence[InvoiceLineIn], order: OrderIn) -> list[LineResult]:
    pairs = {line.position: _pair(line, order) for line in lines}
    times = Counter(row.id for row in pairs.values() if isinstance(row, OrderLineIn))
    _supporting_documents(case, order, set(times))

    results = []
    for line in lines:
        position, target = line.position, pairs[line.position]
        first = len(case.reasons)
        case.distrust("the invoice", _gaps(line, "qty", "unit_price"), position)
        if line.qty is not None and line.qty <= 0:
            sentence = f"the quantity is {plain(line.qty)}. It must be more than 0."
            case.add("NEEDS_REVIEW", sentence, position, code="quantity_not_positive")
        facts: dict[str, Any] = {}
        if isinstance(target, str):
            problem = _UNPAIRED[target].format(number=order.number)
            case.add("NEEDS_REVIEW", f"{problem}. A person must pair it.", position, code=target)
        else:
            if times[target.id] > 1:
                case.add(
                    "NEEDS_REVIEW",
                    f"line {_order_line(target)} of order {order.number} is billed on more than one"
                    " line of this invoice.",
                    position, code="line_split",
                )  # fmt: skip
            together = [row for row in lines if pairs[row.position] == target]
            facts = _compare_line(case, line, target, order, together)
        outcomes = [reason.outcome for reason in case.reasons[first:]]
        results.append(
            LineResult(
                line=position, invoice_line_id=line.id, invoiced=line.qty,
                invoice_price=line.unit_price,
                outcome=min(outcomes, key=WORST_FIRST.index, default="MATCHED"), **facts,
            )
        )  # fmt: skip
    return results


def _compare_line(
    case: _Case,
    line: InvoiceLineIn,
    target: OrderLineIn,
    order: OrderIn,
    together: Sequence[InvoiceLineIn],
) -> dict[str, Any]:
    """Adds the reasons for one paired line. Returns the facts for its row in the result."""
    position, goods = line.position, target.receipt_required
    needed = ("unit_price",) if goods else ("unit_price", "qty")
    case.distrust(f"order {order.number}", _gaps(target, *needed), position)
    case.price(line, target, order)

    # A quantity below zero never makes room for more.
    here = sum((max(row.qty or Decimal(0), Decimal(0)) for row in together), Decimal(0))
    before = sum(
        (max(row.qty or Decimal(0), Decimal(0))
         for earlier in case.snapshot.earlier for row in earlier.lines
         if _pair(row, order) == target),
        Decimal(0),
    )  # fmt: skip
    facts: dict[str, Any] = {
        "po_line_id": target.id, "po_line": _order_line(target), "ordered": target.qty,
        "order_price": target.unit_price, "invoiced_before": before,
    }  # fmt: skip

    if goods is None:
        case.add(
            "NEEDS_REVIEW",
            f"order {order.number} doesn't say whether this is goods or a service.",
            position, code="goods_or_service_unknown",
        )  # fmt: skip
        return facts
    if not goods:
        if target.qty is not None:
            against = f"ordered on order {order.number}"
            case.quantity(line, "QTY_VS_ORDERED", here, before, target.qty, against)
        return {**facts, "mode": "two_way"}

    facts["mode"] = "three_way"
    found = sorted(
        (
            (receipt, row)
            for receipt in case.snapshot.receipts for row in receipt.lines
            if _pair(row, order) == target
        ),
        key=lambda pair: (pair[0].number or "", str(pair[0].document_id), pair[1].position),
    )  # fmt: skip
    if not found:
        case.add(
            "INCOMPLETE", f"waiting for a goods receipt on order {order.number}.", position,
            code="awaiting_receipt",
        )  # fmt: skip
        return facts
    sources = list({receipt.document_id: receipt for receipt, _ in found}.values())
    facts["receipts"] = [Source(document_id=r.document_id, number=r.number) for r in sources]
    for receipt, row in found:
        case.distrust(f"receipt {receipt.number}", _gaps(row, "accepted_qty"), position)
    quantities = [row.accepted_qty for _, row in found if row.accepted_qty is not None]
    if len(quantities) == len(found):
        accepted = facts["accepted"] = sum(quantities, Decimal(0))
        numbers = ", ".join(receipt.number or "no number" for receipt in sources)
        label = "receipt" if len(sources) == 1 else "receipts"
        against = f"accepted on order {order.number} ({label} {numbers})"
        case.quantity(line, "QTY_VS_RECEIVED", here, before, accepted, against)
    return facts


def _supporting_documents(case: _Case, order: OrderIn, billed: set[UUID]) -> None:
    """What is unsure in the other documents and doesn't belong to one line of this invoice."""

    def elsewhere(row: ReceiptLineIn) -> bool:
        target = _pair(row, order)
        return isinstance(target, OrderLineIn) and target.id not in billed

    unsure = set(order.unchecked)
    for row in order.lines:
        if row.id not in billed:
            unsure |= set(row.unchecked)
    case.distrust_document(f"order {order.number}", order, unsure)

    for receipt in case.snapshot.receipts:
        what = f"receipt {receipt.number}"
        unsure = set(receipt.unchecked)
        for line in receipt.lines:
            if elsewhere(line):
                unsure |= _gaps(line, "accepted_qty")
        case.distrust_document(what, receipt, unsure)
        if any(isinstance(_pair(line, order), str) for line in receipt.lines):
            case.add(
                "NEEDS_REVIEW",
                f"A line of {what} can't be paired with order {order.number}, so it isn't counted.",
                code="receipt_unclear",
            )

    for earlier in case.snapshot.earlier:
        unclear = (
            not earlier.lines
            or bool(earlier.unreadable_pages)
            or any(
                _gaps(row, "qty") & {"qty"}
                or (row.qty is not None and row.qty <= 0)
                or isinstance(_pair(row, order), str)
                for row in earlier.lines
            )
        )
        if unclear:
            case.add(
                "NEEDS_REVIEW",
                f"It isn't certain how much earlier invoice {earlier.number} billed on order"
                f" {order.number}.",
                code="earlier_invoice_unclear",
            )
