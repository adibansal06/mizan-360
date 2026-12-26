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
    discount: str | None = None  # rupees for the whole line


@dataclass(frozen=True)
class Order:
    number: str
    date: dt.date
    items: tuple[Item, ...]
    issued: bool = True  # False: nobody has this order; the items only describe the invoice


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
    unit: str | None = None
    description: str | None = None
    rate: int | None = None  # only when it differs from the invoice's GST rate on purpose
    amount: str | None = None  # only when the printed amount is wrong on purpose
    show_hsn: bool = True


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
    subtotal: str | None = None  # the same
    file: str = "invoice.pdf"
    show_item_codes: bool = True
    billed_by: str | None = None  # when it isn't the vendor on the purchase order
    vendor_name: str | None = None  # a variant of the vendor's name
    gstin: str | None = None  # as printed when it is wrong on purpose; "" for none
    po_reference: str = "header"  # or "notes" / "none"
    charges: tuple[tuple[str, str], ...] = ()  # not on the purchase order
    round_off: str | None = None
    igst_by_mistake: bool = False
    ambiguous_amount: str | None = None  # the gold field printed as 1.234,50
    currency: str = "INR"


@dataclass(frozen=True)
class CreditNote:
    """Supporting evidence for the invoice under test (policy section 4)."""

    number: str
    date: dt.date
    po_line: int
    qty: str
    file: str = "credit-note.pdf"


@dataclass(frozen=True)
class ExtraUpload:
    """A file of the set that is uploaded again under the wrong type."""

    document: str
    uploaded_as: str
    flags: tuple[str, ...]


@dataclass(frozen=True)
class Line:
    line: int  # position on the invoice, from 1
    po_line: int | None  # None, like mode and outcome: there is no purchase order
    mode: str | None  # three_way (goods) or two_way (service)
    outcome: str | None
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
    earlier: Invoice | None = None  # from the same vendor, against the same order
    credit_note: CreditNote | None = None
    extra_uploads: tuple[ExtraUpload, ...] = ()
    tax_inclusive: bool = False  # on the order and on the invoice
