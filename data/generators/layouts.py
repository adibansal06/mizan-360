"""The pieces that all page templates share, and the dev templates.

Designed from the usual fields of a GST invoice; not copied from any real document.
"""

import datetime as dt
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from reportlab.lib.colors import HexColor
from reportlab.platypus import Flowable, KeepTogether, Spacer, Table, TableStyle

from .model import Item, Receipt
from .parties import BUYER, Party
from .render import (
    REGULAR,
    WIDTH,
    Align,
    Pen,
    Recorded,
    Text,
    Value,
    amount_in_words,
    date_with_dots,
    date_with_month,
    indian,
)

BLACK = HexColor("#000000")
Style = list[tuple[Any, ...]]


@dataclass(frozen=True)
class PrintedLine:
    item: Item
    qty: Decimal
    price: Decimal
    amount: Decimal
    rate: int
    discount: Decimal | None = None


@dataclass(frozen=True)
class PrintedInvoice:
    """Everything an invoice layout needs, already worked out."""

    vendor: Party
    number: str
    date: dt.date
    due: dt.date | None
    date_as_printed: str | None
    po_number: str
    lines: tuple[PrintedLine, ...]
    show_line_numbers: bool
    notes: str | None
    rate: int
    subtotal: Decimal
    taxes: tuple[tuple[str, Decimal, Decimal], ...]  # (CGST / SGST / IGST, rate, amount)
    grand_total: Decimal
    phone: str
    account: str
    vehicle: str
    show_item_codes: bool = True
    po_reference: str = "header"
    charges: tuple[tuple[str, Decimal], ...] = ()
    round_off: Decimal | None = None
    ambiguous_amount: str | None = None
    currency: str = "INR"
    tax_inclusive: bool = False

    @property
    def tax_total(self) -> Decimal:
        return sum((amount for _, _, amount in self.taxes), Decimal(0))


@dataclass(frozen=True)
class PrintedOrder:
    vendor: Party
    number: str
    date: dt.date
    lines: tuple[PrintedLine, ...]
    rate: int
    subtotal: Decimal
    tax_total: Decimal
    grand_total: Decimal
    tax_inclusive: bool = False


@dataclass(frozen=True)
class PrintedCreditNote:
    vendor: Party
    number: str
    date: dt.date
    invoice_number: str
    line: PrintedLine
    taxes: tuple[tuple[str, Decimal, Decimal], ...]
    grand_total: Decimal


@dataclass(frozen=True)
class PrintedReceipt:
    vendor: Party
    order_number: str
    items: tuple[Item, ...]
    receipt: Receipt
    vehicle: str


# ---- Shared pieces ----


def amount(name: str, value: Decimal, prefix: str = "") -> Value:
    return Value(name, f"{prefix}{indian(value)}", f"{value:.2f}")


def plain(name: str, text: str) -> Value:
    return Value(name, text, text)


def percent(name: str, rate: Decimal | int) -> Value:
    text = f"{Decimal(rate):f}"
    return Value(name, f"{text}%", text)


def rupee(raw: str) -> Value:
    return Value("currency", raw, "INR")


def invoice_date(doc: PrintedInvoice, form: Callable[[dt.date], str]) -> Value:
    if doc.date_as_printed:
        return Value("document_date", doc.date_as_printed, None, "ambiguous")
    return Value("document_date", form(doc.date), doc.date.isoformat())


def iso_value(name: str, value: dt.date, form: Callable[[dt.date], str]) -> Value:
    return Value(name, form(value), value.isoformat())


def order_in_header(doc: PrintedInvoice) -> Value | None:
    return plain("po_reference", doc.po_number) if doc.po_reference == "header" else None


def note_parts(doc: PrintedInvoice) -> list[list[str | Value]]:
    """One entry per paragraph of notes."""
    notes: list[list[str | Value]] = [[doc.notes]] if doc.notes else []
    if doc.po_reference == "notes":
        notes.append(["Against your order ", plain("po_reference", doc.po_number), "."])
    return notes


def charge_rows(doc: PrintedInvoice, prefix: str = "") -> list[tuple[Value, Value]]:
    return [
        (
            plain(f"extra_charges.{n}.description", label),
            amount(f"extra_charges.{n}.amount", value, prefix),
        )
        for n, (label, value) in enumerate(doc.charges)
    ]


def place_of_supply() -> Value:
    return Value("place_of_supply", BUYER.state, BUYER.state_code)


def grid(rows: Sequence[list[Any]], widths: list[float], style: Style, repeat: int = 0) -> Table:
    base: Style = [("VALIGN", (0, 0), (-1, -1), "TOP"), ("FONTNAME", (0, 0), (-1, -1), REGULAR)]
    table = Table(rows, colWidths=widths, repeatRows=repeat)
    table.setStyle(TableStyle(base + style))
    return table


def head(pen: Pen, labels: Sequence[tuple[str, Align]], color: str = "#000000") -> list[object]:
    return [pen(label, bold=True, align=align, color=color) for label, align in labels]


# ---- Invoice, dev: L01, boxed grid ----


def invoice_l01(doc: PrintedInvoice, log: Recorded) -> list[Flowable]:
    pen = Pen(log, 8)
    vendor = doc.vendor
    box: Style = [("GRID", (0, 0), (-1, -1), 0.6, BLACK)]

    def pair(label: str, value: Value) -> list[Text]:
        return [pen(label, size=7), pen(value, bold=True)]

    seller = [
        pen(plain("vendor_name", vendor.name), bold=True, size=11),
        pen(vendor.address),
        pen(f"Phone: {doc.phone}   Email: {vendor.email}"),
        pen("GSTIN: ", plain("vendor_gstin", vendor.gstin), bold=True),
    ]
    details = [
        [
            pair("Invoice No.", plain("document_number", doc.number)),
            pair("Dated", invoice_date(doc, date_with_month)),
        ],
        [
            pair("Purchase Order No.", order)
            if (order := order_in_header(doc))
            else [pen("Reverse Charge", size=7), pen("No")],
            pair("Due Date", iso_value("due_date", doc.due, date_with_month))
            if doc.due
            else [pen("Terms: 30 days", size=7)],
        ],
        [
            pair("Place of Supply", place_of_supply()),
            [pen("Vehicle No.", size=7), pen(doc.vehicle)],
        ],
    ]
    half = WIDTH / 2
    top = grid(
        [[seller, grid(details, [half / 2, half / 2], box)]],
        [half, half],
        [
            *box,
            *[(f"{side}PADDING", (1, 0), (1, 0), 0) for side in ("LEFT", "RIGHT", "TOP", "BOTTOM")],
        ],
    )
    buyer = grid(
        [
            [
                [
                    pen("Bill To", size=7),
                    pen(plain("buyer_name", BUYER.name), bold=True),
                    pen(BUYER.address),
                    pen("GSTIN: ", plain("buyer_gstin", BUYER.gstin)),
                ],
                [pen("Ship To", size=7), pen("Northline central warehouse"), pen(BUYER.address)],
            ]
        ],
        [half, half],
        box,
    )
    rows: list[list[object]] = [
        head(
            pen,
            [
                ("S.No", "center"),
                ("Item Code", "left"),
                ("Description", "left"),
                ("HSN/SAC", "center"),
                ("Qty", "right"),
                ("Unit", "center"),
                ("Rate", "right"),
                ("GST", "right"),
                ("Taxable Value", "right"),
            ],
        )
    ]
    for n, line in enumerate(doc.lines):
        at = f"lines.{n}."
        rows.append(
            [
                pen(plain(at + "line_no", str(n + 1)), align="center")
                if doc.show_line_numbers
                else "",
                pen(plain(at + "item_code", line.item.code)),
                pen(plain(at + "description", line.item.description)),
                pen(plain(at + "hsn_sac", line.item.hsn), align="center"),
                pen(plain(at + "qty", f"{line.qty:f}"), align="right"),
                pen(plain(at + "unit", line.item.unit), align="center"),
                pen(amount(at + "unit_price", line.price), align="right"),
                pen(percent(at + "tax_rate", doc.rate), align="right"),
                pen(amount(at + "amount", line.amount), align="right"),
            ]
        )
    items = grid(rows, [34, 72, WIDTH - 399, 58, 38, 34, 58, 34, 71], box, repeat=1)
    totals: list[list[object]] = [
        [pen("Taxable Value"), pen(amount("subtotal", doc.subtotal, "₹ "), align="right")]
    ]
    for name, rate, tax in doc.taxes:
        key = name.lower()
        totals.append(
            [
                pen(f"{name} @ ", percent(f"{key}_rate", rate)),
                pen(amount(key, tax, "₹ "), align="right"),
            ]
        )
    totals.append([pen("Total Tax"), pen(amount("tax_total", doc.tax_total, "₹ "), align="right")])
    if doc.round_off is not None:
        totals.append([pen("Round off"), pen(amount("round_off", doc.round_off), align="right")])
    totals += [
        [
            pen("Grand Total", bold=True, size=9),
            pen(amount("grand_total", doc.grand_total, "₹ "), bold=True, size=9, align="right"),
        ],
    ]
    left: list[object] = [
        pen("Amount in words", size=7),
        pen(amount_in_words(doc.grand_total), bold=True),
        Spacer(1, 6),
        pen("All amounts are in ", rupee("INR"), ".", size=7),
        pen(f"Bank: Demo Bank   A/c: {doc.account}   IFSC: DEMO0000001", size=7),
    ]
    if notes := note_parts(doc):
        left += [Spacer(1, 6), pen("Terms and notes", size=7), *[pen(*n, size=7) for n in notes]]
    summary = grid(
        [[left, grid(totals, [86, 108], [("LINEBELOW", (0, 0), (-1, -2), 0.4, BLACK)])]],
        [WIDTH - 206, 206],
        box,
    )
    sign = grid(
        [
            [
                pen("We declare that this invoice shows the actual price of the supply.", size=7),
                [
                    pen(f"For {vendor.name}", align="right"),
                    Spacer(1, 26),
                    pen("Authorised Signatory", align="right", size=7),
                ],
            ]
        ],
        [half, half],
        box,
    )
    return [
        pen("TAX INVOICE", bold=True, size=13, align="center"),
        Spacer(1, 6),
        top,
        buyer,
        items,
        KeepTogether([summary, sign]),
    ]


# ---- Invoice, dev: L02, colour band, rows without vertical lines ----


def invoice_l02(doc: PrintedInvoice, log: Recorded) -> list[Flowable]:
    pen = Pen(log, 7.5)
    vendor, blue = doc.vendor, "#1F4E79"
    letterhead = grid(
        [
            [
                [
                    pen(plain("vendor_name", vendor.name), bold=True, size=14, color=blue),
                    Spacer(1, 3),
                    pen(vendor.address),
                    pen("GSTIN ", plain("vendor_gstin", vendor.gstin)),
                ],
                [
                    pen("Invoice", size=20, align="right", color=blue),
                    Spacer(1, 6),
                    pen("Original for recipient", align="right"),
                ],
            ]
        ],
        [WIDTH - 170, 170],
        [
            ("LINEBELOW", (0, 0), (-1, -1), 1.5, HexColor(blue)),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
        ],
    )
    strip: list[tuple[str, Value | str]] = [
        ("INVOICE #", plain("document_number", doc.number)),
        ("INVOICE DATE", invoice_date(doc, dt.date.isoformat)),
        (
            "PAYMENT DUE",
            iso_value("due_date", doc.due, dt.date.isoformat) if doc.due else "Net 30 days",
        ),
        ("YOUR PO", plain("po_reference", doc.po_number)),
        ("CURRENCY", rupee("INR")),
    ]
    meta = grid(
        [
            [pen(label, size=6.5, color="#555555") for label, _ in strip],
            [pen(value, bold=True, size=8.5) for _, value in strip],
        ],
        [WIDTH / 5] * 5,
        [("BACKGROUND", (0, 0), (-1, -1), HexColor("#EAF1F8"))],
    )
    customer = [
        pen("BILLED TO", size=6.5, color="#555555"),
        pen(plain("buyer_name", BUYER.name), bold=True, size=8.5),
        pen(BUYER.address),
        pen(
            "GSTIN ",
            plain("buyer_gstin", BUYER.gstin),
            "   |   Place of supply: ",
            place_of_supply(),
        ),
    ]
    numbered = doc.show_line_numbers
    labels: list[tuple[str, Align]] = [
        ("Product", "left"),
        ("SKU", "left"),
        ("HSN", "left"),
        ("Quantity", "right"),
        ("UoM", "left"),
        ("Unit price", "right"),
        ("Tax", "right"),
        ("Net amount", "right"),
    ]
    widths = [0.0, 74, 54, 56, 36, 62, 32, 76]
    if numbered:
        labels.insert(0, ("#", "left"))
        widths.insert(0, 24)
    widths[widths.index(0.0)] = WIDTH - sum(widths)
    rows: list[list[object]] = [head(pen, labels, "#FFFFFF")]
    for n, line in enumerate(doc.lines):
        at = f"lines.{n}."
        row: list[object] = [pen(plain(at + "line_no", str(n + 1)))] if numbered else []
        row += [
            pen(plain(at + "description", line.item.description)),
            pen(plain(at + "item_code", line.item.code)),
            pen(plain(at + "hsn_sac", line.item.hsn)),
            pen(plain(at + "qty", f"{line.qty:f}"), align="right"),
            pen(plain(at + "unit", line.item.unit)),
            pen(amount(at + "unit_price", line.price), align="right"),
            pen(percent(at + "tax_rate", doc.rate), align="right"),
            pen(amount(at + "amount", line.amount), align="right"),
        ]
        rows.append(row)
    items = grid(
        rows,
        widths,
        [
            ("BACKGROUND", (0, 0), (-1, 0), HexColor(blue)),
            ("LINEBELOW", (0, 1), (-1, -1), 0.4, HexColor("#BBBBBB")),
            ("TOPPADDING", (0, 1), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 1), (-1, -1), 5),
        ],
        repeat=1,
    )
    totals: list[list[object]] = [
        [pen("Subtotal"), pen(amount("subtotal", doc.subtotal, "₹"), align="right")]
    ]
    for name, rate, tax in doc.taxes:
        key = name.lower()
        totals.append(
            [
                pen(f"{name} (", percent(f"{key}_rate", rate), ")"),
                pen(amount(key, tax, "₹"), align="right"),
            ]
        )
    totals.append(
        [
            pen("Amount payable", bold=True, size=9, color="#FFFFFF"),
            pen(
                amount("grand_total", doc.grand_total, "₹"),
                bold=True,
                size=9,
                align="right",
                color="#FFFFFF",
            ),
        ]
    )
    bank: list[Flowable] = [
        pen("PAY BY BANK TRANSFER", size=6.5, color="#555555"),
        pen(f"Demo Bank, account {doc.account}, IFSC DEMO0000001"),
        pen(f"Questions: {vendor.email}, {doc.phone}"),
    ]
    if doc.notes:
        bank += [Spacer(1, 6), pen("NOTES", size=6.5, color="#555555"), pen(doc.notes)]
    foot = grid(
        [
            [
                bank,
                grid(
                    totals,
                    [100, 110],
                    [("BACKGROUND", (0, -1), (-1, -1), HexColor(blue))],
                ),
            ]
        ],
        [WIDTH - 222, 222],
        [],
    )
    thanks = pen("This is a computer generated invoice and needs no signature.", size=6.5)
    return [
        letterhead,
        Spacer(1, 8),
        meta,
        Spacer(1, 10),
        *customer,
        Spacer(1, 10),
        items,
        Spacer(1, 8),
        KeepTogether([foot, Spacer(1, 10), thanks]),
    ]


# ---- Invoice, dev: L03, ledger style, totals inside the item table ----


def invoice_l03(doc: PrintedInvoice, log: Recorded) -> list[Flowable]:
    pen = Pen(log, 8)
    vendor = doc.vendor

    def entry(label: str, *value: str | Value) -> list[object]:
        return [pen(label), pen(": ", *value)]

    left = [
        entry("Bill No.", plain("document_number", doc.number)),
        entry("Bill Date", invoice_date(doc, date_with_dots)),
    ]
    if doc.due:
        left.append(entry("Pay By", iso_value("due_date", doc.due, date_with_dots)))
    left.append(entry("Buyer's Order", plain("po_reference", doc.po_number)))
    right = [
        entry("Party", plain("buyer_name", BUYER.name)),
        entry("Address", BUYER.address),
        entry("Party GSTIN", plain("buyer_gstin", BUYER.gstin)),
        entry("Supply State", place_of_supply()),
    ]
    half = WIDTH / 2
    tight: Style = [("TOPPADDING", (0, 0), (-1, -1), 1), ("BOTTOMPADDING", (0, 0), (-1, -1), 1)]
    parties = grid(
        [[grid(left, [76, half - 90], tight), grid(right, [70, half - 84], tight)]],
        [half, half],
        [("LINEABOVE", (0, 0), (-1, 0), 1, BLACK), ("LINEBELOW", (0, 0), (-1, -1), 1, BLACK)],
    )
    labels: list[tuple[str, Align]] = [
        ("Sl", "center"),
        ("Particulars", "left"),
        ("Code", "left"),
        ("HSN/SAC", "left"),
        ("GST %", "right"),
        ("Quantity", "right"),
        ("Rate", "right"),
        ("per", "left"),
    ]
    rows: list[list[object]] = [
        [*head(pen, labels), pen("Amount (", rupee("₹"), ")", bold=True, align="right")]
    ]
    for n, line in enumerate(doc.lines):
        at = f"lines.{n}."
        rows.append(
            [
                pen(plain(at + "line_no", str(n + 1)), align="center")
                if doc.show_line_numbers
                else "",
                pen(plain(at + "description", line.item.description), bold=True),
                pen(plain(at + "item_code", line.item.code)),
                pen(plain(at + "hsn_sac", line.item.hsn)),
                pen(percent(at + "tax_rate", doc.rate), align="right"),
                pen(plain(at + "qty", f"{line.qty:f}"), align="right"),
                pen(amount(at + "unit_price", line.price), align="right"),
                pen(plain(at + "unit", line.item.unit)),
                pen(amount(at + "amount", line.amount), align="right"),
            ]
        )
    first_total = len(rows)

    def total_row(label: Text, value: Value, bold: bool = False) -> None:
        rows.append(["", label, "", "", "", "", "", "", pen(value, bold=bold, align="right")])

    total_row(pen("Total before tax", align="right"), amount("subtotal", doc.subtotal))
    for label, value in charge_rows(doc):
        total_row(pen(label, align="right"), value)
    for name, rate, tax in doc.taxes:
        key = name.lower()
        total_row(
            pen(f"Output {name} ", percent(f"{key}_rate", rate), align="right"), amount(key, tax)
        )
    total_row(
        pen("TOTAL", bold=True, align="right"), amount("grand_total", doc.grand_total, "₹ "), True
    )
    last = len(rows) - 1
    items = grid(
        rows,
        [24, WIDTH - 411, 68, 58, 36, 58, 58, 32, 77],
        [
            ("BOX", (0, 0), (-1, -1), 1, BLACK),
            ("LINEAFTER", (0, 0), (-2, -1), 0.4, BLACK),
            ("LINEBELOW", (0, 0), (-1, 0), 0.8, BLACK),
            ("LINEABOVE", (0, first_total), (-1, first_total), 0.4, BLACK),
            ("LINEABOVE", (0, last), (-1, last), 0.8, BLACK),
        ],
        repeat=1,
    )
    closing: list[Flowable] = [
        Spacer(1, 6),
        pen(f"Amount chargeable: {amount_in_words(doc.grand_total)}"),
        pen("Total tax: ", amount("tax_total", doc.tax_total, "₹ ")),
        Spacer(1, 6),
        pen(f"Remit to Demo Bank, a/c {doc.account}, IFSC DEMO0000001", size=7),
    ]
    if doc.notes:
        closing += [Spacer(1, 6), pen(f"Remarks: {doc.notes}", size=7)]
    closing += [
        Spacer(1, 18),
        pen(f"for {vendor.name}", bold=True, align="right"),
        Spacer(1, 24),
        pen("Partner / Manager", align="right"),
    ]
    return [
        pen(plain("vendor_name", vendor.name), bold=True, size=13, align="center"),
        pen(vendor.address, align="center"),
        pen(f"Tel {doc.phone}", align="center"),
        pen("GSTIN/UIN: ", plain("vendor_gstin", vendor.gstin), align="center"),
        Spacer(1, 6),
        pen("GST BILL", bold=True, size=10, align="center"),
        Spacer(1, 4),
        parties,
        Spacer(1, 8),
        items,
        KeepTogether(closing),
    ]


# ---- Purchase order and goods receipt, dev ----


def order_p01(doc: PrintedOrder, log: Recorded) -> list[Flowable]:
    pen = Pen(log, 7.5)
    vendor, green = doc.vendor, "#2F5D50"
    top = grid(
        [
            [
                [
                    pen(plain("buyer_name", BUYER.name), bold=True, size=12, color=green),
                    pen(BUYER.address),
                    pen("GSTIN ", plain("buyer_gstin", BUYER.gstin)),
                ],
                [
                    pen("PURCHASE ORDER", bold=True, size=12, align="right"),
                    pen("PO No. ", plain("document_number", doc.number), bold=True, align="right"),
                    pen(
                        "Date ",
                        iso_value("document_date", doc.date, lambda d: date_with_month(d, " ")),
                        align="right",
                    ),
                    pen("Currency ", rupee("INR"), align="right"),
                ],
            ]
        ],
        [WIDTH - 190, 190],
        [("LINEBELOW", (0, 0), (-1, -1), 1, HexColor(green))],
    )
    supplier = [
        pen("Supplier", bold=True, color=green),
        pen(plain("vendor_name", vendor.name), bold=True, size=9),
        pen(vendor.address),
        pen("GSTIN ", plain("vendor_gstin", vendor.gstin)),
    ]
    rows: list[list[object]] = [
        head(
            pen,
            [
                ("Line", "center"),
                ("Item code", "left"),
                ("Description", "left"),
                ("Type", "left"),
                ("HSN/SAC", "left"),
                ("Qty", "right"),
                ("Unit", "left"),
                ("Unit rate", "right"),
                ("GST", "right"),
                ("Amount", "right"),
            ],
        )
    ]
    for n, line in enumerate(doc.lines):
        at = f"lines.{n}."
        kind = line.item.kind
        rows.append(
            [
                pen(plain(at + "line_no", str(n + 1)), align="center"),
                pen(plain(at + "item_code", line.item.code)),
                pen(plain(at + "description", line.item.description)),
                pen(Value(at + "goods_or_service", kind.capitalize(), kind)),
                pen(plain(at + "hsn_sac", line.item.hsn)),
                pen(plain(at + "qty", f"{line.qty:f}"), align="right"),
                pen(plain(at + "unit", line.item.unit)),
                pen(amount(at + "unit_price", line.price), align="right"),
                pen(percent(at + "tax_rate", doc.rate), align="right"),
                pen(amount(at + "amount", line.amount), align="right"),
            ]
        )
    items = grid(
        rows,
        [34, 70, WIDTH - 427, 46, 54, 38, 32, 58, 32, 63],
        [
            ("BACKGROUND", (0, 0), (-1, 0), HexColor("#DDE9E5")),
            ("GRID", (0, 0), (-1, -1), 0.3, HexColor("#888888")),
        ],
        repeat=1,
    )
    totals = grid(
        [
            [pen("Order value"), pen(amount("subtotal", doc.subtotal, "₹ "), align="right")],
            [pen("GST"), pen(amount("tax_total", doc.tax_total, "₹ "), align="right")],
            [
                pen("Total order value", bold=True),
                pen(amount("grand_total", doc.grand_total, "₹ "), bold=True, align="right"),
            ],
        ],
        [100, 110],
        [("LINEABOVE", (0, -1), (-1, -1), 0.6, BLACK)],
    )
    totals.hAlign = "RIGHT"
    terms = pen(
        "Quote this order number on the invoice. Goods are accepted only after inspection at our "
        "warehouse. Payment: 30 days from the invoice.",
        size=7,
    )
    signed = pen("Authorised by: Procurement, Northline", align="right")
    return [
        top,
        Spacer(1, 8),
        *supplier,
        Spacer(1, 10),
        items,
        Spacer(1, 6),
        KeepTogether([totals, Spacer(1, 10), terms, Spacer(1, 24), signed]),
    ]


def receipt_g01(doc: PrintedReceipt, log: Recorded) -> list[Flowable]:
    pen = Pen(log, 8)
    vendor, receipt = doc.vendor, doc.receipt
    line: Style = [("GRID", (0, 0), (-1, -1), 0.5, BLACK)]
    details = grid(
        [
            [
                pen("GRN No.: ", plain("document_number", receipt.number), bold=True),
                pen("GRN Date: ", iso_value("document_date", receipt.date, date_with_month)),
            ],
            [
                pen("Against PO: ", plain("po_reference", doc.order_number)),
                pen(f"Vehicle: {doc.vehicle}"),
            ],
            [
                pen("Supplier: ", plain("vendor_name", vendor.name)),
                pen("Supplier GSTIN: ", plain("vendor_gstin", vendor.gstin)),
            ],
        ],
        [WIDTH / 2, WIDTH / 2],
        line,
    )
    rows: list[list[object]] = [
        head(
            pen,
            [
                ("PO line", "center"),
                ("Item code", "left"),
                ("Material", "left"),
                ("Unit", "left"),
                ("Received", "right"),
                ("Rejected", "right"),
                ("Accepted", "right"),
            ],
        )
    ]
    for n, (po_line, received, rejected) in enumerate(receipt.rows):
        at, item = f"lines.{n}.", doc.items[po_line - 1]
        accepted = Decimal(received) - Decimal(rejected)
        rows.append(
            [
                pen(plain(at + "line_no", str(po_line)), align="center"),
                pen(plain(at + "item_code", item.code)),
                pen(plain(at + "description", item.description)),
                pen(plain(at + "unit", item.unit)),
                pen(plain(at + "received_qty", received), align="right"),
                pen(plain(at + "rejected_qty", rejected), align="right"),
                pen(plain(at + "accepted_qty", f"{accepted:f}"), align="right"),
            ]
        )
    items = grid(rows, [44, 80, WIDTH - 334, 36, 58, 58, 58], line, repeat=1)
    signatures = grid(
        [[pen("Received by: Stores"), pen("Inspected by: Quality"), pen("Warehouse In-charge")]],
        [WIDTH / 3] * 3,
        [],
    )
    return [
        pen(BUYER.name, bold=True, size=11, align="center"),
        pen(BUYER.address, align="center"),
        Spacer(1, 4),
        pen("GOODS RECEIPT NOTE", bold=True, size=11, align="center"),
        Spacer(1, 8),
        details,
        Spacer(1, 8),
        items,
        KeepTogether([Spacer(1, 40), signatures]),
    ]
