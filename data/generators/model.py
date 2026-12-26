"""What a case set is made of. Money and quantities are Decimal; no float anywhere."""

import datetime as dt
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

PAISA = Decimal("0.01")


def money(value: Decimal) -> Decimal:
    return value.quantize(PAISA, ROUND_HALF_UP)


@dataclass(frozen=True)
class Item:
    code: str
    description: str
    hsn: str
    unit: str
    price: str
    qty: str
    kind: str = "goods"  # or "service"; printed on the purchase order


@dataclass(frozen=True)
class Order:
    number: str
    date: dt.date
    items: tuple[Item, ...]


@dataclass(frozen=True)
class Receipt:
    file: str
    number: str
    date: dt.date
    rows: tuple[tuple[int, str, str], ...]  # (order line, received, rejected)


@dataclass(frozen=True)
class Billed:
    """One invoice line. What isn't given is copied from the purchase order line."""

    po_line: int
    qty: str | None = None
    price: str | None = None


@dataclass(frozen=True)
class Invoice:
    number: str
    date: dt.date
    due: dt.date | None
    lines: tuple[Billed, ...]
    date_as_printed: str | None = None  # only for an ambiguous date
    show_line_numbers: bool = True
    notes: str | None = None
    grand_total: str | None = None  # only when the printed total is wrong on purpose


@dataclass(frozen=True)
class Line:
    line: int  # position on the invoice, from 1
    po_line: int
    mode: str  # three_way (goods) or two_way (service)
    outcome: str
    grns: tuple[str, ...] = ()


@dataclass(frozen=True)
class Reason:
    outcome: str
    rule: str | None = None  # policy rule ID
    code: str | None = None  # policy reason code
    line: int | None = None  # None: the whole invoice
    difference: str | None = None  # units, or rupees (per unit for a price)


@dataclass(frozen=True)
class Expected:
    outcome: str
    lines: tuple[Line, ...]
    reasons: tuple[Reason, ...] = ()
    flags: tuple[str, ...] = ()


@dataclass(frozen=True)
class Step:
    documents: tuple[str, ...]  # everything present at this step, not only what is new
    gold: Expected
    e2e: Expected
    marked_as: str = "not_marked"  # or goods / service
    invoice: str = "invoice.pdf"


@dataclass(frozen=True)
class Case:
    id: str
    split: str
    layout: str
    edge_cases: tuple[str, ...]
    vendor: str
    rate: int  # GST %
    order: Order
    invoice: Invoice
    steps: tuple[Step, ...]
    receipts: tuple[Receipt, ...] = field(default=())
    clean_baseline: bool = False
