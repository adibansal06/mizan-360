"""The matching rules: docs/RECONCILIATION_POLICY.md, sections 2 and 3.

`reconcile()` is a pure function. It has no database and no clock, so a stored snapshot always
gives the same result again. It contains no limit: every one comes from the client's policy, and a
missing one is an error. Raise VERSION when a change here could change a result.
"""

import re
from collections import Counter
from collections.abc import Collection, Iterable, Mapping, Sequence
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field

from mizan.extraction import parse
from mizan.reconciliation.invoice_numbers import is_similar, normalised

VERSION = "4"

Outcome = Literal[
    "MATCHED", "MATCHED_WITHIN_TOLERANCE", "NEEDS_REVIEW", "INCOMPLETE", "MISMATCH", "HOLD"
]
Mode = Literal["three_way", "two_way"]

WORST_FIRST: tuple[Outcome, ...] = (
    "HOLD", "MISMATCH", "INCOMPLETE", "NEEDS_REVIEW", "MATCHED_WITHIN_TOLERANCE", "MATCHED",
)  # fmt: skip

# Checks of the policy that don't exist yet. They go into every snapshot, and while there is one,
# nothing can be MATCHED. Empty since version 3: tests/test_every_rule.py has a case for each rule
# of the policy. A new rule goes in here until it is built.
NOT_BUILT: tuple[str, ...] = ()
# The same list in version 1, whose snapshots don't hold it. Never change it.
_NOT_BUILT_IN_1 = (
    "LINE_ARITHMETIC", "TOTALS", "EXTRA_CHARGE", "GST_RATE", "GST_HEAD", "GSTIN_VALID",
    "VENDOR_CONSISTENCY", "CURRENCY", "UNIT", "DUPLICATE_HARD", "DUPLICATE_SOFT",
)  # fmt: skip
# Versions without BUYER and without the order's GST rates. Their snapshots can't say so: they name
# only the rules that were missing on purpose. Never change it.
_WITHOUT_THE_ORDERS_TAX = ("1", "2", "3")
# As in frontend/src/words.ts (a test compares them).
_IN_WORDS = {
    "LINE_ARITHMETIC": "quantity times price on each line",
    "TOTALS": "totals",
    "EXTRA_CHARGE": "extra charges such as freight",
    "GST_RATE": "GST rates",
    "GST_HEAD": "the right kind of GST (CGST and SGST, or IGST)",
    "GSTIN_VALID": "the supplier's GSTIN",
    "BUYER": "that the buyer is the company of the order",
    "CURRENCY": "currency",
    "UNIT": "units",
    "DUPLICATE_HARD": "the same invoice sent twice",
    "DUPLICATE_SOFT": "possible duplicates",
}
_NEED_AN_ORDER = ("PRICE_VARIANCE", "QTY_VS_RECEIVED", "QTY_VS_ORDERED")
_ALSO_NEED_AN_ORDER = ("CURRENCY", "UNIT")  # since version 3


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
    # Since version 3. `unsure`: every value that is printed, but not certain. A value that is null
    # and not listed there isn't printed.
    unit: str | None = None
    unsure: list[str] = []


class InvoiceLineIn(Billed):
    id: UUID
    position: int
    unit_price: Decimal | None
    amount: Decimal | None = None  # before tax
    discount: Decimal | None = None
    tax_rate: Decimal | None = None


class ChargeIn(_Input):
    """Freight, packing and other charges, which aren't rows of the table."""

    description: str | None
    amount: Decimal | None
    unchecked: list[str] = []


class Printed(_Input):
    """What the invoice prints outside its table."""

    subtotal: Decimal | None = None
    discount: Decimal | None = None
    tax_total: Decimal | None = None
    grand_total: Decimal | None = None
    cgst_rate: Decimal | None = None
    cgst: Decimal | None = None
    sgst_rate: Decimal | None = None
    sgst: Decimal | None = None
    igst_rate: Decimal | None = None
    igst: Decimal | None = None
    round_off: Decimal | None = None
    vendor_gstin: str | None = None
    buyer_gstin: str | None = None
    place_of_supply: str | None = None  # the state code


class OrderLineIn(Billed):
    id: UUID
    position: int
    line_no: str | None
    unit_price: Decimal | None
    receipt_required: bool | None  # goods: yes, service: no, null: not known
    tax_rate: Decimal | None = None  # since version 4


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
    currency: str | None = None
    buyer_gstin: str | None = None  # since version 4
    unsure: list[str] = []
    lines: list[OrderLineIn]


class ReceiptIn(_Document):
    document_id: UUID
    vendor_id: UUID | None = None
    lines: list[ReceiptLineIn]


class EarlierInvoice(_Document):
    """An invoice on the same order that counts before this one (runs._earlier)."""

    lines: list[Billed]


class OtherInvoice(_Input):
    """One of the same vendor that came in before this one, and has the same or a similar number or
    the same order. Without one of those it can't be a duplicate, whatever the policy says."""

    invoice_id: UUID
    document_id: UUID
    number: str | None
    document_date: date | None
    grand_total: Decimal | None
    currency: str | None
    po_reference: str | None
    unsure: list[str] = []  # of those: not certain
    is_rejected: bool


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
    # Since version 3. Older snapshots name the rules that use these as not built.
    printed: Printed = Printed()
    unsure: list[str] = []
    charges: list[ChargeIn] = []
    gst_rates: list[Decimal] = []  # that are valid
    state_codes: list[str] = []
    document_date: date | None = None
    copies: list[OtherInvoice] = []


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


def cents(value: Decimal) -> Decimal:
    """Half a paisa rounds up, everywhere (policy, section 1)."""
    return value.quantize(Decimal("0.01"), ROUND_HALF_UP)


def _names(fields: Iterable[str]) -> str:
    return ", ".join(sorted({field.replace("_", " ") for field in fields}))


_SHORT = {"gstin", "gst", "cgst", "sgst", "igst"}


def _capitals(names: str) -> str:
    """vendor gstin -> vendor GSTIN"""
    return re.sub(r"[a-z]+", lambda m: m[0].upper() if m[0] in _SHORT else m[0], names)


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


def order_line_of(row: Billed | ReceiptLineIn, order: OrderIn) -> OrderLineIn | None:
    """The order's line that the rules compared this row with. Null: there is no certain one."""
    found = _pair(row, order)
    return None if isinstance(found, str) else found


_UNPAIRED = {
    "line_unpaired": "no line of order {number} has the same item code",
    "line_ambiguous": "more than one line of order {number} has the same item code",
    "line_conflict": "it names a line of order {number} that has another item code",
}


class _Case:
    """One evaluation: the snapshot, the policy and the reasons found so far."""

    def __init__(self, snapshot: ReconInput, config: RuleConfig, version: str) -> None:
        self.snapshot, self.config, self.version = snapshot, config, version
        self.reasons: list[Reason] = []
        self.not_checked: list[str] = []
        # What the trust gate says about this invoice: line -> which reason. And the checks that
        # can't run because of it: line -> rule names.
        self._gate: dict[int | None, int] = {}
        self._waiting: dict[int | None, list[str]] = {}

    def add(self, outcome: Outcome, sentence: str, line: int | None = None, **more: Any) -> None:
        whole = f"Line {line}: {sentence}" if line else sentence[:1].upper() + sentence[1:]
        self.reasons.append(
            Reason(outcome=outcome, line=line, sentence=whole, version=self.version, **more)
        )

    def skip(self, *rules: str) -> None:
        self.not_checked += [rule for rule in rules if rule not in self.not_checked]

    def needs(
        self, rule: str, values: Mapping[str, object], unsure: Collection[str],
        line: int | None = None, *, optional: Collection[str] = (),
        gated: Collection[str] = (), what: str = "the invoice",
    ) -> bool:  # fmt: skip
        """May this rule use these values? If not, it says which one it needs, and nothing passes.

        A value that isn't printed is only allowed if it is `optional`, and an uncertain one never
        is. `gated`: the trust gate has already named these, so its reason says what waits for it.
        """
        missing = {
            name for name, value in values.items()
            if name in unsure or name in gated or (value is None and name not in optional)
        }  # fmt: skip
        if not missing:
            return False
        self.skip(rule)
        if missing & set(gated):
            waiting = self._waiting.setdefault(line, [])
            waiting += [rule] if rule not in waiting else []
        if names := _names(missing - set(gated)):
            verb = "are" if "," in names else "is"
            self.add(
                "NEEDS_REVIEW",
                f"{_capitals(names)} on {what} {verb} missing or not certain. Mizan needs this to"
                f" check: {_IN_WORDS[rule]}.",
                line, rule=rule, code="value_needed", values={"fields": names},
            )  # fmt: skip
        return True

    def say_what_waits(self) -> None:
        for line, rules in self._waiting.items():
            words = ", ".join(_IN_WORDS[rule] for rule in rules)
            reason = self.reasons[self._gate[line]]
            sentence = f"{reason.sentence} Until then Mizan can't check: {words}."
            self.reasons[self._gate[line]] = reason.model_copy(update={"sentence": sentence})

    def compare(
        self, rule: str, difference: Decimal, limit_name: str, sentence: str,
        line: int | None = None, **values: Decimal,
    ) -> None:  # fmt: skip
        """Two amounts that must agree. A difference of exactly the limit is within it."""
        if not difference:
            return
        limit: Decimal = getattr(self.config, limit_name)
        within = abs(difference) <= limit
        self.add(
            "MATCHED_WITHIN_TOLERANCE" if within else "MISMATCH",
            f"{sentence} The difference of {self.money(abs(difference))} is"
            f" {'within' if within else 'over'} the limit of {money(limit, 'INR')}.",
            line, rule=rule, values={name: str(value) for name, value in values.items()},
            difference=abs(difference), limits={limit_name: str(limit)},
        )  # fmt: skip

    def money(self, value: Decimal) -> str:
        return money(value, self.snapshot.currency)

    def distrust(
        self, what: str, fields: Iterable[str], line: int | None = None, *, own: bool = False
    ) -> None:
        """TRUST_GATE: a critical field that is missing, or not verified on the page. `own`: of the
        invoice itself."""
        if names := _names(fields):
            sentence = f"{names} on {what} must be checked by a person."
            if own:
                self._gate[line] = len(self.reasons)
            self.add("NEEDS_REVIEW", sentence, line, rule="TRUST_GATE", values={"fields": names})

    def distrust_document(
        self, what: str, document: _Document, fields: Iterable[str], *, own: bool = False
    ) -> None:
        self.distrust(what, fields, own=own)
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


def reconcile(snapshot: ReconInput, config: RuleConfig, version: str = VERSION) -> Result:
    """`version`: only to replay a stored result, with the version that made it. The rules that
    didn't exist then stay out: its snapshot names them, or `_WITHOUT_THE_ORDERS_TAX` does."""
    case = _Case(snapshot, config, version)
    invoice = f"invoice {snapshot.number}" if snapshot.number else "the invoice"
    case.distrust_document(invoice, snapshot, snapshot.unchecked, own=True)
    if not snapshot.vendor_confirmed:
        case.add(
            "NEEDS_REVIEW", "The vendor hasn't been confirmed by a person yet.",
            code="vendor_unconfirmed",
        )  # fmt: skip
    if not snapshot.lines:
        case.add("NEEDS_REVIEW", "No line was read from the invoice.", code="no_lines")

    lines = sorted(snapshot.lines, key=lambda line: line.position)
    not_built = _NOT_BUILT_IN_1 if snapshot.not_built is None else snapshot.not_built
    case.skip(*not_built)
    if snapshot.not_built:
        names = ", ".join(_IN_WORDS.get(rule, rule) for rule in snapshot.not_built)
        case.add(
            "NEEDS_REVIEW",
            f"Mizan can't check everything yet, so a person must look at: {names}.",
            code="checks_not_built",
        )
    if not _same_vendor(case):
        case.skip("VENDOR_CONSISTENCY")
    if snapshot.order is None:
        _no_order(case)
        case.skip(*_NEED_AN_ORDER)
        if "UNIT" not in not_built:
            case.skip(*_ALSO_NEED_AN_ORDER)
        if version not in _WITHOUT_THE_ORDERS_TAX:
            case.skip("BUYER")
        results = [
            LineResult(
                line=line.position, invoice_line_id=line.id, outcome=None, invoiced=line.qty,
                invoice_price=line.unit_price,
            )
            for line in lines
        ]  # fmt: skip
        for line in lines:
            case.distrust("the invoice", _gaps(line, "qty", "unit_price"), line.position, own=True)
    else:
        results = _compare(case, lines, snapshot.order)
        if "CURRENCY" not in not_built:
            _same_currency(case, snapshot.order)
            _same_units(case, lines, snapshot.order)
        if version not in _WITHOUT_THE_ORDERS_TAX:
            _same_buyer(case, snapshot.order)
            _same_rates(case, lines, snapshot.order)
    if "TOTALS" not in not_built:
        _arithmetic(case, lines)
        _totals(case, lines)
        _charges(case)
        _gst(case, lines)
    if "DUPLICATE_HARD" not in not_built:
        _duplicates(case)
    case.say_what_waits()
    if snapshot.order is not None:  # the checks above add to the outcome of their line
        results = [
            row.model_copy(update={"outcome": _worst(case.reasons, row.line)}) for row in results
        ]

    reasons = sorted(
        case.reasons,
        key=lambda r: (WORST_FIRST.index(r.outcome), r.line or 0, r.rule or r.code or "",
                       r.sentence),
    )  # fmt: skip
    outcome = reasons[0].outcome if reasons else "MATCHED"
    return Result(outcome=outcome, reasons=reasons, lines=results, not_checked=case.not_checked)


def _worst(reasons: Iterable[Reason], line: int) -> Outcome:
    outcomes = [reason.outcome for reason in reasons if reason.line == line]
    return min(outcomes, key=WORST_FIRST.index, default="MATCHED")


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
        case.distrust("the invoice", _gaps(line, "qty", "unit_price"), position, own=True)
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
        results.append(
            LineResult(
                line=position, invoice_line_id=line.id, invoiced=line.qty,
                invoice_price=line.unit_price, outcome=_worst(case.reasons, position), **facts,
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


# ---- The invoice's own sums. Every amount before tax, unless it says otherwise. ----

_LINE_GATE = ("qty", "unit_price")  # what the trust gate asks of every row


def _arithmetic(case: _Case, lines: Sequence[InvoiceLineIn]) -> None:
    """LINE_ARITHMETIC: quantity times price, less the discount, is the amount."""
    for line in lines:
        values = {"qty": line.qty, "unit_price": line.unit_price, "discount": line.discount,
                  "amount": line.amount}  # fmt: skip
        if case.needs(
            "LINE_ARITHMETIC", values, line.unsure, line.position, optional=["discount"],
            gated=_gaps(line, *_LINE_GATE),
        ):  # fmt: skip
            continue
        assert line.qty is not None and line.unit_price is not None and line.amount is not None  # noqa: S101 - `needs` has checked them
        discount = abs(line.discount or Decimal(0))  # some print it with a minus. It never adds
        right = cents(line.qty * line.unit_price - discount)
        less = f" less a discount of {case.money(discount)}" if discount else ""
        case.compare(
            "LINE_ARITHMETIC", line.amount - right, "line_abs",
            f"{plain(line.qty)} x {case.money(line.unit_price)}{less} is {case.money(right)}, but"
            f" the amount is {case.money(line.amount)}.",
            line.position, calculated=right, amount=line.amount,
        )  # fmt: skip


def _totals(case: _Case, lines: Sequence[InvoiceLineIn]) -> None:
    """TOTALS: the rows give the subtotal, the rate gives the tax, and together with the charges,
    the discount and the round-off they give the grand total."""
    printed, unsure, gated = case.snapshot.printed, case.snapshot.unsure, case.snapshot.unchecked
    if not lines:
        case.skip("TOTALS")  # reported as `no_lines`
        return
    stops = [
        case.needs("TOTALS", {"amount": line.amount}, line.unsure, line.position,
                   gated=_gaps(line, *_LINE_GATE) & {"amount"})
        for line in lines
    ]  # fmt: skip
    taxes = {"cgst": printed.cgst, "sgst": printed.sgst, "igst": printed.igst}
    values = {"subtotal": printed.subtotal, "discount": printed.discount, **taxes,
              "tax_total": printed.tax_total, "round_off": printed.round_off,
              "grand_total": printed.grand_total}  # fmt: skip
    # Many invoices print each tax but no total tax.
    optional = {"discount", "round_off", *taxes}
    optional |= {"tax_total"} if any(tax is not None for tax in taxes.values()) else set()
    stops.append(case.needs("TOTALS", values, unsure, optional=optional, gated=gated))
    for charge in case.snapshot.charges:
        stops.append(charge.amount is None or bool(charge.unchecked))
        if stops[-1]:
            name = f"the charge {charge.description or 'without a name'}"
            case.needs("TOTALS", {"amount": None}, (), what=name)
    if any(stops):
        return
    subtotal, total = printed.subtotal, printed.grand_total
    assert subtotal is not None and total is not None  # noqa: S101 - `needs` has checked them

    each = [tax for tax in taxes.values() if tax is not None]
    tax = sum(each, Decimal(0)) if printed.tax_total is None else printed.tax_total
    if each and printed.tax_total is not None:  # the same tax printed twice is never added
        apart = sum(each, Decimal(0))
        case.compare(
            "TOTALS", tax - apart, "total_abs",
            f"CGST, SGST and IGST add up to {case.money(apart)}, but the total tax is"
            f" {case.money(tax)}.",
            calculated=apart, tax_total=tax,
        )  # fmt: skip

    taxable = _subtotal(case, lines, subtotal)
    _tax_amount(case, lines, taxable, tax)

    round_off = printed.round_off or Decimal(0)
    if abs(round_off) > case.config.total_abs:  # or it could hide any difference
        case.compare(
            "TOTALS", round_off, "total_abs", f"the round-off is {case.money(round_off)}.",
            round_off=round_off,
        )  # fmt: skip
    right = taxable + tax + round_off
    parts = [f"subtotal {case.money(subtotal)}"]
    if taxable != subtotal:
        parts = [f"{case.money(taxable)} before tax"]
    parts.append(f"tax {case.money(tax)}")
    parts += [f"round-off {case.money(round_off)}"] if round_off else []
    case.compare(
        "TOTALS", total - right, "total_abs",
        f"{' + '.join(parts)} is {case.money(right)}, but the grand total is {case.money(total)}.",
        calculated=right, grand_total=total,
    )  # fmt: skip


def _subtotal(case: _Case, lines: Sequence[InvoiceLineIn], subtotal: Decimal) -> Decimal:
    """Compares the subtotal with the rows. Gives the amount that is taxed: with the charges, and
    after the discount.

    Invoices print the subtotal before or after those two, so each way is right. The first one that
    fits best is taken, and none can hide a charge: EXTRA_CHARGE always names it.
    """
    zero = Decimal(0)
    rows = sum((line.amount or zero for line in lines), zero)
    charges = sum((charge.amount or zero for charge in case.snapshot.charges), zero)
    on_rows = sum((abs(line.discount or zero) for line in lines), zero)
    discount = abs(case.snapshot.printed.discount or zero)
    # What the subtotal should be, and what is still to be added to it.
    if discount and discount == on_rows:  # only says what the rows have already taken off
        ways = [
            (rows, charges),
            (rows + charges, zero),
            (rows + discount, charges - discount),
            (rows + charges + discount, -discount),
        ]
    else:
        ways = [(rows, charges - discount), (rows - discount, charges),
                (rows + charges, -discount), (rows + charges - discount, zero)]  # fmt: skip
    right, to_add = min(ways, key=lambda way: abs(subtotal - way[0]))
    if abs(subtotal - right) > case.config.total_abs:
        right, to_add = ways[0]
    case.compare(
        "TOTALS", subtotal - right, "total_abs",
        f"the lines add up to {case.money(right)}, but the subtotal is {case.money(subtotal)}.",
        calculated=right, subtotal=subtotal,
    )  # fmt: skip
    return subtotal + to_add


def _tax_amount(
    case: _Case, lines: Sequence[InvoiceLineIn], taxable: Decimal, tax: Decimal
) -> None:
    """The tax follows from its rate. Otherwise a wrong tax would pass, as long as it was added up
    correctly. Rounding once, for each line or for each half (CGST and SGST) is all right."""
    whole, is_sure = _invoice_rate(case)
    rates = {line.tax_rate for line in lines}
    if not is_sure or (whole is None and (None in rates or any("tax_rate" in line.unsure
                                                              for line in lines))):  # fmt: skip
        return  # GST_RATE says what is missing
    rows = sum((line.amount or Decimal(0) for line in lines), Decimal(0))
    halves = (1, 2)
    right: list[Decimal] = []
    if whole is None and len(rates) == 1:
        whole = lines[0].tax_rate
    if whole is not None:
        charges = sum((charge.amount or Decimal(0) for charge in case.snapshot.charges), Decimal(0))
        bases = {taxable, taxable - charges}  # EXTRA_CHARGE names the charge, taxed or not
        right = [n * cents(base * whole / 100 / n) for base in sorted(bases, reverse=True)
                 for n in halves]  # fmt: skip
    elif taxable != rows:
        case.add(
            "NEEDS_REVIEW",
            "The lines have different GST rates, and there is a charge or a discount on the whole"
            " invoice. A person must check the tax.",
            rule="TOTALS",
        )  # fmt: skip
        return
    if taxable == rows:
        right += [
            sum((n * cents((line.amount or 0) * rate / 100 / n) for line in lines
                 if (rate := line.tax_rate if whole is None else whole) is not None), Decimal(0))
            for n in halves
        ]  # fmt: skip
    best = min(right, key=lambda amount: abs(tax - amount))
    rate_words = "at the rates of the lines" if whole is None else f"of {plain(whole)}%"
    case.compare(
        "TOTALS", tax - best, "total_abs",
        f"GST {rate_words} on {case.money(taxable)} is {case.money(best)}, but the tax is"
        f" {case.money(tax)}.",
        calculated=best, tax=tax,
    )  # fmt: skip


def _charges(case: _Case) -> None:
    """EXTRA_CHARGE. An order's own charges aren't read, so a person looks at every charge."""
    for charge in case.snapshot.charges:
        name = charge.description or "without a name"
        amount = "" if charge.amount is None else f" of {case.money(charge.amount)}"
        case.add(
            "NEEDS_REVIEW", f"The charge {name}{amount} isn't on a line of the order.",
            rule="EXTRA_CHARGE",
            values={"charge": charge.description,
                    "amount": None if charge.amount is None else str(charge.amount)},
        )  # fmt: skip


# ---- GST ----


def _invoice_rate(case: _Case) -> tuple[Decimal | None, bool]:
    """The rate for the whole invoice, or null if none is printed. False: it isn't certain."""
    printed = case.snapshot.printed
    halves = {"cgst_rate": printed.cgst_rate, "sgst_rate": printed.sgst_rate}
    if any(name in case.snapshot.unsure for name in (*halves, "igst_rate")):
        return None, False
    if any(halves.values()):
        if None in halves.values():
            return None, False
        return sum((rate or Decimal(0) for rate in halves.values()), Decimal(0)), True
    return printed.igst_rate, True


def _gst(case: _Case, lines: Sequence[InvoiceLineIn]) -> None:
    _gst_rates(case, lines)
    _gst_head(case)
    _gstin(case)


def _gst_rates(case: _Case, lines: Sequence[InvoiceLineIn]) -> None:
    """GST_RATE: every line has the invoice's rate, and it is one that exists."""
    printed, unsure = case.snapshot.printed, case.snapshot.unsure

    def valid(rate: Decimal, line: int | None = None) -> None:
        if rate not in case.snapshot.gst_rates:
            case.add(
                "NEEDS_REVIEW", f"{plain(rate)}% isn't a GST rate that Mizan knows.", line,
                rule="GST_RATE", values={"rate": str(rate)},
            )  # fmt: skip

    whole, is_sure = _invoice_rate(case)
    if not is_sure:
        halves = {"cgst_rate": printed.cgst_rate, "sgst_rate": printed.sgst_rate}
        optional = () if any(halves.values()) else tuple(halves)
        values = {**halves, "igst_rate": printed.igst_rate}
        case.needs("GST_RATE", values, unsure, optional=(*optional, "igst_rate"))
        return
    on_rows = any(line.tax_rate is not None or "tax_rate" in line.unsure for line in lines)
    if whole is None and not on_rows:
        case.needs("GST_RATE", {"tax_rate": None}, ())
        return
    if whole is not None:
        valid(whole)
        if printed.cgst_rate and printed.cgst_rate != printed.sgst_rate:
            case.add(
                "NEEDS_REVIEW",
                f"CGST is {plain(printed.cgst_rate)}% and SGST is"
                f" {plain(printed.sgst_rate or Decimal(0))}%. They must be the same.",
                rule="GST_RATE",
            )  # fmt: skip
    for line in lines if on_rows else ():
        if case.needs("GST_RATE", {"tax_rate": line.tax_rate}, line.unsure, line.position):
            continue
        rate = line.tax_rate or Decimal(0)
        if whole is not None and rate != whole:
            case.add(
                "NEEDS_REVIEW",
                f"the GST rate is {plain(rate)}%, but the invoice's is {plain(whole)}%.",
                line.position, rule="GST_RATE", code="tax_rate_mismatch",
                values={"line": str(rate), "invoice": str(whole)},
            )  # fmt: skip
        if rate != whole:
            valid(rate, line.position)


def _gst_head(case: _Case) -> None:
    """GST_HEAD: CGST and SGST within one state, IGST between two."""
    snapshot, printed = case.snapshot, case.snapshot.printed
    taxes = {"cgst": printed.cgst, "sgst": printed.sgst, "igst": printed.igst}
    # The place of supply decides, and the buyer's state only if it isn't printed.
    place: dict[str, str | None] = {"place_of_supply": printed.place_of_supply}
    if printed.place_of_supply is None and "place_of_supply" not in snapshot.unsure:
        place = {"buyer_gstin": printed.buyer_gstin}
    no_tax = printed.tax_total == 0 and "tax_total" not in snapshot.unsure
    is_printed = no_tax or any(tax is not None for tax in taxes.values())
    if case.needs(
        "GST_HEAD", {"vendor_gstin": printed.vendor_gstin, **place, **taxes}, snapshot.unsure,
        optional=taxes if is_printed else (), gated=snapshot.unchecked,
    ):  # fmt: skip
        return
    charged = {name for name, tax in taxes.items() if tax}
    ours, theirs = (printed.vendor_gstin or "")[:2], next(iter(place.values())) or ""
    right = {"cgst", "sgst"} if ours == theirs[:2] else {"igst"}
    if charged and charged != right:
        where = "within one state" if ours == theirs[:2] else "between two states"
        words = {True: "CGST and SGST", False: "IGST"}
        case.add(
            "NEEDS_REVIEW",
            f"This is a supply {where} ({ours} to {theirs[:2]}), so the tax should be"
            f" {words['cgst' in right]}. The invoice charges"
            f" {' and '.join(sorted(charged)).upper().replace(' AND ', ' and ')}.",
            rule="GST_HEAD", code="wrong_tax_head",
            values={"supplier_state": ours, "place_of_supply": theirs[:2]},
        )  # fmt: skip


def _gstin(case: _Case) -> None:
    """GSTIN_VALID: the supplier's, by its form, check digit and state."""
    gstin = case.snapshot.printed.vendor_gstin
    if case.needs(
        "GSTIN_VALID", {"vendor_gstin": gstin}, case.snapshot.unsure, gated=case.snapshot.unchecked
    ):
        return
    try:
        parse.to_value("gstin", gstin or "")
    except parse.Unreadable:
        case.add("NEEDS_REVIEW", "The supplier's GSTIN isn't valid.", rule="GSTIN_VALID",
                 code="invalid_gstin")  # fmt: skip
        return
    if (state := (gstin or "")[:2]) not in case.snapshot.state_codes:
        case.add(
            "NEEDS_REVIEW", f"The supplier's GSTIN starts with {state}, which is no state's code.",
            rule="GSTIN_VALID",
        )  # fmt: skip


# ---- CURRENCY and UNIT: the same as on the order. Nothing is converted. ----


def _same_currency(case: _Case, order: OrderIn) -> None:
    ours, theirs = case.snapshot.currency, order.currency
    stops = [
        case.needs("CURRENCY", {"currency": ours}, case.snapshot.unsure),
        case.needs("CURRENCY", {"currency": theirs}, order.unsure, what=f"order {order.number}"),
    ]
    if not any(stops) and ours != theirs:
        case.add(
            "MISMATCH",
            f"The invoice is in {ours}, but order {order.number} is in {theirs}. Mizan doesn't"
            " convert.",
            rule="CURRENCY", values={"invoice": ours, "order": theirs},
        )  # fmt: skip


def _same_units(case: _Case, lines: Sequence[InvoiceLineIn], order: OrderIn) -> None:
    for line in lines:
        target = _pair(line, order)
        if isinstance(target, str):
            case.skip("UNIT")  # it is already in review
            continue
        stops = [
            case.needs("UNIT", {"unit": line.unit}, line.unsure, line.position),
            case.needs("UNIT", {"unit": target.unit}, target.unsure, line.position,
                       what=f"order {order.number}"),
        ]  # fmt: skip
        ours, theirs = ((row.unit or "").rstrip(".") for row in (line, target))
        if not any(stops) and not _same(ours, theirs):
            case.add(
                "NEEDS_REVIEW",
                f"the unit is {line.unit}, but on order {order.number} it is {target.unit}. Mizan"
                " doesn't convert.",
                line.position, rule="UNIT", values={"invoice": line.unit, "order": target.unit},
            )  # fmt: skip


# ---- BUYER, and GST_RATE against the order. What the order doesn't print stops nothing. ----


def _same_buyer(case: _Case, order: OrderIn) -> None:
    """Characters 3 to 12 of a GSTIN are the company's PAN. Another state of it is fine."""
    ours, theirs = case.snapshot.printed.buyer_gstin, order.buyer_gstin
    if theirs is None and "buyer_gstin" not in order.unsure:
        case.skip("BUYER")
        return
    stops = [
        case.needs("BUYER", {"buyer_gstin": ours}, case.snapshot.unsure),
        case.needs("BUYER", {"buyer_gstin": theirs}, order.unsure, what=f"order {order.number}"),
    ]
    if any(stops) or ours is None or theirs is None or parse.pan_of(ours) == parse.pan_of(theirs):
        return
    case.add(
        "NEEDS_REVIEW",
        f"The invoice is for another company than order {order.number}: the buyer's GSTIN is"
        f" {ours}, and on the order it is {theirs}. The PAN inside them must be the same.",
        rule="BUYER", code="another_buyer", values={"invoice": ours, "order": theirs},
    )  # fmt: skip


def _same_rates(case: _Case, lines: Sequence[InvoiceLineIn], order: OrderIn) -> None:
    """GST_RATE compares an invoice with itself, so a wrong rate that adds up would pass there."""
    whole, _ = _invoice_rate(case)
    for line in lines:
        target = _pair(line, order)
        if isinstance(target, str):
            continue  # it is already in review
        if case.needs(
            "GST_RATE", {"tax_rate": target.tax_rate}, target.unsure, line.position,
            optional=["tax_rate"], what=f"order {order.number}",
        ):  # fmt: skip
            continue
        ours, theirs = whole if line.tax_rate is None else line.tax_rate, target.tax_rate
        if ours is None or "tax_rate" in line.unsure or theirs is None or ours == theirs:
            continue  # _gst_rates names a rate that is missing or uncertain on the invoice
        tax = None
        if line.amount is not None and "amount" not in {*line.unsure, *line.unchecked}:
            tax = cents(line.amount * abs(ours - theirs) / 100)
        words = (
            "" if tax is None or line.amount is None
            else f" On {case.money(line.amount)} that is {case.money(tax)}"
                 f" {'more' if ours > theirs else 'less'} tax."
        )  # fmt: skip
        case.add(
            "NEEDS_REVIEW",
            f"the GST rate is {plain(ours)}%, but on order {order.number} it is {plain(theirs)}%."
            f"{words}",
            line.position, rule="GST_RATE", code="tax_rate_not_ordered", difference=tax,
            values={"invoice": str(ours), "order": str(theirs)},
        )  # fmt: skip


# ---- DUPLICATE_HARD and DUPLICATE_SOFT ----


def _financial_year(day: date) -> int:
    """April to March, named after the year it starts in."""
    return day.year if day.month > 3 else day.year - 1


def _duplicates(case: _Case) -> None:
    snapshot = case.snapshot
    ours = {"document_number": snapshot.number, "document_date": snapshot.document_date,
            "grand_total": snapshot.printed.grand_total}  # fmt: skip
    for rule, names in (("DUPLICATE_HARD", ("document_number", "document_date")),
                        ("DUPLICATE_SOFT", tuple(ours))):  # fmt: skip
        values = {name: ours[name] for name in names}
        case.needs(rule, values, snapshot.unsure, gated=snapshot.unchecked)
    doubts = {*snapshot.unsure, *snapshot.unchecked}
    for other in snapshot.copies:
        if snapshot.number is None or other.number is None:
            continue  # no signal but the order, and this invoice is already in review
        is_same = normalised(snapshot.number) == normalised(other.number) != ""
        days = snapshot.document_date, other.document_date
        years = {_financial_year(day) for day in days if day is not None}
        if is_same and (None in days or len(years) == 1):
            is_sure = (
                snapshot.vendor_confirmed and None not in days
                and not {"document_number", "document_date"} & doubts
                and not {"number", "document_date"} & set(other.unsure)
            )  # fmt: skip
            _is_copy(
                case,
                "DUPLICATE_HARD",
                other,
                "has the same number",
                "HOLD" if is_sure else "NEEDS_REVIEW",
                "duplicate" if is_sure else None,
            )
        else:
            _soft(case, other, is_similar(snapshot.number, other.number), doubts)


def _soft(case: _Case, other: OtherInvoice, similar: bool, doubts: Collection[str]) -> None:
    """Close in amount and date, and a similar number or the same order."""
    snapshot, config = case.snapshot, case.config
    same_order = other.po_reference is not None and other.po_reference == snapshot.po_reference
    if not (similar or same_order):
        return
    if None not in (snapshot.currency, other.currency) and snapshot.currency != other.currency:
        return
    day = None if "document_date" in doubts else snapshot.document_date
    total = None if "grand_total" in doubts else snapshot.printed.grand_total
    their_day = None if "document_date" in other.unsure else other.document_date
    their_total = None if "grand_total" in other.unsure else other.grand_total
    if day and their_day and abs((day - their_day).days) > config.dup_days:
        return
    if (
        total is not None and their_total is not None
        and abs(total - their_total) > abs(their_total) * config.dup_amount_pct / 100
    ):  # fmt: skip
        return
    if day is None or total is None:
        return  # the trust gate, or `needs`, says so
    unknown = [name for name, value in (("date", their_day), ("grand total", their_total))
               if value is None]  # fmt: skip
    signal = "has a similar number" if similar else "is for the same order"
    why = f"{signal}, a close amount and a close date"
    if unknown:
        why = f"{signal}, and its {' and '.join(unknown)} must be checked before it is ruled out"
    limits = {"dup_amount_pct": str(config.dup_amount_pct), "dup_days": str(config.dup_days)}
    _is_copy(case, "DUPLICATE_SOFT", other, why, "NEEDS_REVIEW", None, limits)


def _is_copy(
    case: _Case, rule: str, other: OtherInvoice, why: str, outcome: Outcome, code: str | None,
    limits: dict[str, str] | None = None,
) -> None:  # fmt: skip
    day = other.document_date
    when = f" of {day.day} {_MONTHS[day.month - 1]} {day.year}" if day else ""
    amount = (
        "" if other.grand_total is None else f" over {money(other.grand_total, other.currency)}"
    )
    rejected = " It was rejected." if other.is_rejected else ""
    case.add(
        outcome, f"Invoice {other.number}{when}{amount} from the same vendor {why}.{rejected}",
        rule=rule, code=code or "possible_duplicate", limits=limits or {},
        values={
            "document_id": str(other.document_id), "number": other.number,
            "date": day.isoformat() if day else None,
            "amount": None if other.grand_total is None else str(other.grand_total),
        },
    )  # fmt: skip


_MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
