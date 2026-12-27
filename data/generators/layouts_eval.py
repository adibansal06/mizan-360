"""The eval templates: five invoice layouts, a purchase order, a goods receipt and a credit note.

Never used for dev sets. Designed from the usual fields of a GST invoice; not copied from any real
document.
"""

import datetime as dt
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from reportlab.lib.colors import HexColor
from reportlab.platypus import Flowable, KeepTogether, Spacer

from .layouts import (
    BLACK,
    PrintedCreditNote,
    PrintedInvoice,
    PrintedOrder,
    PrintedReceipt,
    Style,
    amount,
    charge_rows,
    grid,
    head,
    invoice_date,
    iso_value,
    note_parts,
    order_in_header,
    percent,
    place_of_supply,
    plain,
)
from .parties import BUYER
from .render import (
    WIDTH,
    Align,
    Pen,
    Recorded,
    Text,
    Value,
    amount_in_words,
    date_in_numbers,
    date_with_month,
    indian,
    long_date,
)

# ---- Shared by the eval invoices ----


def money(doc: PrintedInvoice, name: str, value: Decimal, prefix: str = "") -> Value:
    """An amount; written as 1.234,50 if this is the one that has to be ambiguous (EXT-05)."""
    if name == doc.ambiguous_amount:
        swapped = indian(value).translate(str.maketrans(",.", ".,"))
        return Value(name, prefix + swapped, None, "ambiguous")
    return amount(name, value, prefix)


@dataclass(frozen=True)
class Cells:
    """The printable values of one invoice line. None: not printed."""

    line_no: Value | None
    code: Value | None
    description: Value
    hsn: Value | None
    qty: Value
    unit: Value
    price: Value
    discount: Value | None
    rate: Value
    amount: Value


def cells(doc: PrintedInvoice, n: int) -> Cells:
    at, line = f"lines.{n}.", doc.lines[n]
    return Cells(
        line_no=plain(at + "line_no", str(n + 1)) if doc.show_line_numbers else None,
        code=plain(at + "item_code", line.item.code) if doc.show_item_codes else None,
        description=plain(at + "description", line.item.description),
        hsn=plain(at + "hsn_sac", line.item.hsn) if line.item.hsn else None,
        qty=plain(at + "qty", f"{line.qty:f}"),
        unit=plain(at + "unit", line.item.unit),
        price=amount(at + "unit_price", line.price),
        discount=None if line.discount is None else amount(at + "discount", line.discount),
        rate=percent(at + "tax_rate", line.rate),
        amount=money(doc, at + "amount", line.amount),
    )


def has_discounts(doc: PrintedInvoice | PrintedOrder) -> bool:
    return any(line.discount is not None for line in doc.lines)


def currency(doc: PrintedInvoice, raw: str) -> Value:
    if doc.currency != "INR":
        raise ValueError("this layout prints rupees only")
    return Value("currency", raw, "INR")


def totals_rows(
    doc: PrintedInvoice,
    prefix: str,
    subtotal: str,
    tax: str = "{} @ ",
    tax_total: str | None = None,
    round_off: str = "Round off",
) -> list[tuple[list[str | Value], Value]]:
    """Label and value of everything between the lines and the grand total."""
    if doc.tax_inclusive:
        return []
    rows: list[tuple[list[str | Value], Value]] = [
        ([subtotal], amount("subtotal", doc.subtotal, prefix))
    ]
    rows += [([label], value) for label, value in charge_rows(doc, prefix)]
    for name, rate, value in doc.taxes:
        key = name.lower()
        rows.append(([tax.format(name), percent(f"{key}_rate", rate)], amount(key, value, prefix)))
    if tax_total:
        rows.append(([tax_total], amount("tax_total", doc.tax_total, prefix)))
    if doc.round_off is not None:
        rows.append(([round_off], amount("round_off", doc.round_off)))
    return rows


def tight(space: float) -> Style:
    return [("TOPPADDING", (0, 0), (-1, -1), space), ("BOTTOMPADDING", (0, 0), (-1, -1), space)]


def no_side_padding() -> Style:
    return [("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0)]


# ---- Invoice, eval: L04, tinted side column with every detail, open table beside it ----


def invoice_l04(doc: PrintedInvoice, log: Recorded) -> list[Flowable]:
    pen, plum = Pen(log, 7.5), "#5B2A5E"
    vendor = doc.vendor
    side_width = 158.0
    main_width = WIDTH - side_width

    def entry(label: str, *value: str | Value) -> list[Flowable]:
        return [pen(label, size=6.5, color=plum), pen(*value, bold=True, size=8), Spacer(1, 7)]

    side: list[Flowable] = [
        *entry("Invoice number", plain("document_number", doc.number)),
        *entry("Issued", invoice_date(doc, date_with_month)),
    ]
    if doc.due:
        side += entry("Due by", iso_value("due_date", doc.due, date_with_month))
    if order := order_in_header(doc):
        side += entry("Order ref.", order)
    side += [
        *entry("Supplied to state", place_of_supply()),
        Spacer(1, 8),
        pen("Customer", size=6.5, color=plum),
        pen(plain("buyer_name", BUYER.name), bold=True),
        pen(BUYER.address),
        pen("GSTIN"),
        pen(plain("buyer_gstin", BUYER.gstin)),
        Spacer(1, 16),
        pen("Pay to", size=6.5, color=plum),
        pen("Demo Bank"),
        pen(f"A/c {doc.account}"),
        pen("IFSC DEMO0000001"),
        Spacer(1, 16),
        pen("Contact", size=6.5, color=plum),
        pen(doc.phone),
        pen(vendor.email, size=6.5),
    ]

    inner = main_width - 12
    widths = [20, inner - 236, 54, 58, 36, 68]
    labels: list[tuple[str, Align]] = [
        ("No", "left"),
        ("What we supplied", "left"),
        ("Qty", "right"),
        ("Price", "right"),
        ("GST", "right"),
    ]
    rows: list[list[object]] = [
        [
            *head(pen, labels, plum),
            pen("Amount (", currency(doc, "₹"), ")", bold=True, align="right", color=plum),
        ]
    ]
    for n in range(len(doc.lines)):
        cell = cells(doc, n)
        item: list[Text] = [pen(cell.description, bold=True)]
        if cell.code:
            item.append(pen(cell.code, size=6.5))
        if cell.hsn:
            item.append(pen("HSN/SAC ", cell.hsn, size=6.5))
        rows.append(
            [
                pen(cell.line_no) if cell.line_no else "",
                item,
                pen(cell.qty, " ", cell.unit, align="right"),
                pen(cell.price, align="right"),
                pen(cell.rate, align="right"),
                pen(cell.amount, align="right"),
            ]
        )
    items = grid(
        rows,
        widths,
        [
            *[(f"{side_}PADDING", (0, 0), (-1, -1), 3) for side_ in ("LEFT", "RIGHT")],
            ("LINEBELOW", (0, 0), (-1, 0), 1, HexColor(plum)),
            ("LINEBELOW", (0, 1), (-1, -1), 0.3, HexColor("#CCCCCC")),
            *tight(5),
        ],
    )
    totals: list[list[object]] = [
        [pen(*label, align="right"), pen(value, align="right")]
        for label, value in totals_rows(doc, "₹", "Net value", "{} at ", "GST in all", "Rounding")
    ]
    totals.append(
        [
            pen("To pay", bold=True, size=11, align="right", color=plum),
            pen(money(doc, "grand_total", doc.grand_total, "₹"), bold=True, size=11, align="right"),
        ]
    )
    main: list[Flowable] = [
        pen(plain("vendor_name", vendor.name), bold=True, size=13, color=plum),
        pen(vendor.address),
        pen("GSTIN ", plain("vendor_gstin", vendor.gstin)) if vendor.gstin else Spacer(1, 1),
        Spacer(1, 14),
        pen("Tax invoice", size=16),
        Spacer(1, 10),
        items,
        Spacer(1, 8),
        grid(totals, [inner - 120, 120], tight(2)),
        Spacer(1, 10),
        pen(f"In words: {amount_in_words(doc.grand_total)}", size=7),
    ]
    for note in note_parts(doc):
        main += [Spacer(1, 8), pen(*note, size=7)]
    main += [Spacer(1, 30), pen("Signed for the supplier", size=7)]
    return [
        grid(
            [[side, main]],
            [side_width, main_width],
            [
                ("BACKGROUND", (0, 0), (0, 0), HexColor("#F3EAF4")),
                ("LEFTPADDING", (0, 0), (0, 0), 10),
                ("LEFTPADDING", (1, 0), (1, 0), 12),
                ("RIGHTPADDING", (1, 0), (1, 0), 0),
                ("TOPPADDING", (0, 0), (0, 0), 12),
                ("BOTTOMPADDING", (0, 0), (0, 0), 12),
            ],
        )
    ]


# ---- Invoice, eval: L05, the amount first in a dark panel, striped table ----


def invoice_l05(doc: PrintedInvoice, log: Recorded) -> list[Flowable]:
    pen, teal, white = Pen(log, 7.5), "#12484C", "#FFFFFF"
    vendor = doc.vendor

    def slashes(value: dt.date) -> str:
        return date_in_numbers(value, "%d/%m/%Y")

    facts: list[tuple[str, Value]] = [
        ("Document No.", plain("document_number", doc.number)),
        ("Document Date", invoice_date(doc, slashes)),
    ]
    if doc.due:
        facts.append(("Payable by", iso_value("due_date", doc.due, slashes)))
    if order := order_in_header(doc):
        facts.append(("Customer PO", order))
    panel: list[object] = [
        pen("AMOUNT PAYABLE", size=7, color=white),
        pen(money(doc, "grand_total", doc.grand_total, "Rs. "), bold=True, size=16, color=white),
        Spacer(1, 8),
        grid(
            [[pen(label, color=white), pen(v, bold=True, color=white)] for label, v in facts],
            [78, 114],
            [*tight(1), *no_side_padding()],
        ),
    ]
    sender: list[object] = [
        pen(plain("vendor_name", vendor.name), bold=True, size=12, color=teal),
        pen(vendor.address),
    ]
    if vendor.gstin:
        sender.append(pen("GST No. ", plain("vendor_gstin", vendor.gstin)))
    sender += [
        pen(f"{vendor.email}, {doc.phone}"),
        Spacer(1, 12),
        pen("Customer", bold=True, color=teal),
        pen(plain("buyer_name", BUYER.name)),
        pen(BUYER.address),
        pen("GST No. ", plain("buyer_gstin", BUYER.gstin)),
        pen("State of supply ", place_of_supply()),
    ]
    top = grid(
        [[sender, panel]],
        [WIDTH - 212, 212],
        [
            ("BACKGROUND", (1, 0), (1, 0), HexColor(teal)),
            ("LEFTPADDING", (1, 0), (1, 0), 10),
            ("TOPPADDING", (1, 0), (1, 0), 10),
            ("BOTTOMPADDING", (1, 0), (1, 0), 10),
        ],
    )
    discounts = has_discounts(doc)
    labels: list[tuple[str, Align]] = [
        ("Item", "left"),
        ("HSN/SAC", "left"),
        ("Details", "left"),
        ("Part No.", "left"),
        ("Qty", "right"),
        ("UoM", "left"),
        ("Rate", "right"),
        ("GST", "right"),
    ]
    widths = [32.0, 58, 0, 72, 38, 36, 58, 36, 78]
    if discounts:
        labels.insert(7, ("Discount", "right"))
        widths.insert(7, 56)
    if not doc.show_line_numbers:
        del labels[0], widths[0]
    widths[widths.index(0)] = WIDTH - sum(widths)
    rows: list[list[object]] = [
        [
            *head(pen, labels),
            pen("Amount (", currency(doc, "Rs."), ")", bold=True, align="right"),
        ]
    ]
    for n in range(len(doc.lines)):
        cell = cells(doc, n)
        row: list[object] = [
            pen(cell.hsn) if cell.hsn else "",
            pen(cell.description),
            pen(cell.code) if cell.code else "",
            pen(cell.qty, align="right"),
            pen(cell.unit),
            pen(cell.price, align="right"),
            pen(cell.rate, align="right"),
            pen(cell.amount, align="right"),
        ]
        if discounts:
            row.insert(6, pen(cell.discount, align="right") if cell.discount else "")
        if cell.line_no:
            row.insert(0, pen(cell.line_no))
        rows.append(row)
    items = grid(
        rows,
        widths,
        [
            ("LINEABOVE", (0, 0), (-1, 0), 1, HexColor(teal)),
            ("LINEBELOW", (0, 0), (-1, 0), 1, HexColor(teal)),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [HexColor("#FFFFFF"), HexColor("#E8F1F1")]),
        ],
        repeat=1,
    )
    breakdown: list[list[object]] = [[pen("How the amount is made up", bold=True, color=teal), ""]]
    breakdown += [
        [pen(*label), pen(value, align="right")]
        for label, value in totals_rows(doc, "Rs. ", "Value of supply", "{} ", None, "Rounded by")
    ]
    made_up = grid(
        breakdown, [150, 100], [*tight(2), ("LINEBELOW", (0, 0), (-1, 0), 0.5, HexColor(teal))]
    )
    made_up.hAlign = "LEFT"
    closing: list[Flowable] = [Spacer(1, 10), made_up, Spacer(1, 10)]
    for note in note_parts(doc):
        closing += [pen(*note, size=7), Spacer(1, 6)]
    closing.append(pen(f"Transfer to Demo Bank, account {doc.account}, IFSC DEMO0000001.", size=7))
    return [
        pen("GST INVOICE", bold=True, size=9, color=teal),
        Spacer(1, 6),
        top,
        Spacer(1, 14),
        items,
        KeepTogether(closing),
    ]


# ---- Invoice, eval: L06, customer first, two-line items, supplier at the foot ----


def invoice_l06(doc: PrintedInvoice, log: Recorded) -> list[Flowable]:
    pen = Pen(log, 8)
    vendor, prefix = doc.vendor, f"{doc.currency} "
    grey = HexColor("#999999")

    def dots(value: dt.date) -> str:
        return date_in_numbers(value, "%d.%m.%y")

    facts: list[list[object]] = [
        [pen("Inv. Nr."), pen(plain("document_number", doc.number), bold=True)],
        [pen("Dt."), pen(invoice_date(doc, dots))],
    ]
    if doc.due:
        facts.append([pen("Due Dt."), pen(iso_value("due_date", doc.due, dots))])
    if order := order_in_header(doc):
        facts.append([pen("P.O. Nr."), pen(order)])
    facts.append([pen("Vehicle"), pen(doc.vehicle)])
    top = grid(
        [
            [
                [
                    pen("To", size=7),
                    pen(plain("buyer_name", BUYER.name), bold=True, size=10),
                    pen(BUYER.address),
                    pen("GSTIN: ", plain("buyer_gstin", BUYER.gstin)),
                    pen("Place of supply: ", place_of_supply()),
                ],
                grid(facts, [56, 124], [("GRID", (0, 0), (-1, -1), 0.4, grey), *tight(2)]),
            ]
        ],
        [WIDTH - 192, 192],
        no_side_padding(),
    )
    discounts = has_discounts(doc)
    labels: list[tuple[str, Align]] = [
        ("Sr.", "left"),
        ("Goods / services", "left"),
        ("Qty", "right"),
        ("Price", "right"),
        ("Tax %", "right"),
    ]
    widths = [28.0, 0, 70, 66, 44, 84]
    if discounts:
        labels.insert(4, ("Less", "right"))
        widths.insert(4, 60)
    widths[1] = WIDTH - sum(widths)
    total_label = Value("currency", doc.currency, doc.currency)
    rows: list[list[object]] = [
        [*head(pen, labels), pen("Total (", total_label, ")", bold=True, align="right")]
    ]
    for n in range(len(doc.lines)):
        cell = cells(doc, n)
        small: list[str | Value] = []
        if cell.code:
            small += ["Code ", cell.code]
        if cell.hsn:
            small += [" | " if small else "", "HSN/SAC ", cell.hsn]
        item = [pen(cell.description, bold=True)]
        if small:
            item.append(pen(*small, size=7, color="#444444"))
        row: list[object] = [
            pen(cell.line_no) if cell.line_no else "",
            item,
            pen(cell.qty, " ", cell.unit, align="right"),
            pen(cell.price, align="right"),
            pen(cell.rate, align="right"),
            pen(cell.amount, align="right"),
        ]
        if discounts:
            row.insert(4, pen(cell.discount, align="right") if cell.discount else "")
        rows.append(row)
    items = grid(
        rows,
        widths,
        [
            ("LINEABOVE", (0, 0), (-1, 0), 0.8, BLACK),
            ("LINEBELOW", (0, 0), (-1, 0), 0.8, BLACK),
            ("LINEBELOW", (0, 1), (-1, -2), 0.4, grey, "butt", (1, 2)),
            ("LINEBELOW", (0, -1), (-1, -1), 0.8, BLACK),
        ],
        repeat=1,
    )
    totals: list[list[object]] = [
        [pen(*label), pen(value, align="right")]
        for label, value in totals_rows(
            doc, prefix, "Before tax", "Plus {} ", "Tax amount", "Round off (+/-)"
        )
    ]
    totals.append(
        [
            pen("Invoice value", bold=True, size=9),
            pen(
                money(doc, "grand_total", doc.grand_total, prefix), bold=True, size=9, align="right"
            ),
        ]
    )
    figures = grid(
        totals,
        [110, 120],
        [*tight(2), ("LINEABOVE", (0, -1), (-1, -1), 0.8, BLACK)],
    )
    figures.hAlign = "RIGHT"
    supplier: list[object] = [
        pen("Supplier", size=7),
        pen(plain("vendor_name", vendor.name), bold=True, size=10),
        pen(vendor.address),
    ]
    if vendor.gstin:
        supplier.append(pen("GSTIN: ", plain("vendor_gstin", vendor.gstin)))
    supplier.append(pen(f"Ph. {doc.phone}, {vendor.email}"))
    foot = grid(
        [
            [
                supplier,
                [
                    pen(f"Demo Bank, a/c {doc.account}", align="right", size=7),
                    pen("IFSC DEMO0000001", align="right", size=7),
                    Spacer(1, 24),
                    pen("Seal and signature", align="right", size=7),
                ],
            ]
        ],
        [WIDTH - 180, 180],
        [("LINEABOVE", (0, 0), (-1, 0), 0.8, BLACK), *no_side_padding()],
    )
    closing: list[Flowable] = [Spacer(1, 6), figures, Spacer(1, 10)]
    for note in note_parts(doc):
        closing += [pen(*note, size=7), Spacer(1, 6)]
    return [
        pen("TAX INVOICE", size=9, align="right"),
        Spacer(1, 10),
        top,
        Spacer(1, 16),
        items,
        KeepTogether([*closing, Spacer(1, 14), foot]),
    ]


# ---- Invoice, eval: L07, letterhead on the right, details in one strip, totals side by side ----


def invoice_l07(doc: PrintedInvoice, log: Recorded) -> list[Flowable]:
    pen, dark, white = Pen(log, 7.5), "#333333", "#FFFFFF"
    vendor = doc.vendor
    box: Style = [("GRID", (0, 0), (-1, -1), 0.5, HexColor("#666666"))]
    letterhead: list[Flowable] = [
        pen(plain("vendor_name", vendor.name), bold=True, size=15, align="right"),
        pen(vendor.address, align="right"),
    ]
    if vendor.gstin:
        letterhead.append(
            pen("GSTIN - ", plain("vendor_gstin", vendor.gstin), bold=True, align="right")
        )
    letterhead.append(pen(f"{doc.phone} / {vendor.email}", align="right"))
    strip: list[list[Text]] = [
        [
            pen("Tax Invoice No", size=6.5),
            pen(plain("document_number", doc.number), bold=True, size=9),
        ],
        [
            pen("Date of Issue", size=6.5),
            pen(invoice_date(doc, dt.date.isoformat), bold=True, size=9),
        ],
    ]
    if doc.due:
        due = iso_value("due_date", doc.due, dt.date.isoformat)
        strip.append([pen("Due on", size=6.5), pen(due, bold=True, size=9)])
    if order := order_in_header(doc):
        strip.append([pen("Order No", size=6.5), pen(order, bold=True, size=9)])
    meta = grid([strip], [WIDTH / len(strip)] * len(strip), box)
    receiver = [
        pen("Details of receiver", bold=True),
        pen(plain("buyer_name", BUYER.name), ", ", BUYER.address),
        pen(
            "GSTIN - ",
            plain("buyer_gstin", BUYER.gstin),
            " / Place of supply - ",
            place_of_supply(),
        ),
    ]
    labels: list[tuple[str, Align]] = [
        ("Code", "left"),
        ("Description of goods / services", "left"),
        ("HSN/SAC", "center"),
        ("Rate", "right"),
        ("Qty", "right"),
        ("Unit", "center"),
        ("Value", "right"),
        ("GST %", "right"),
    ]
    widths = [72.0, 0, 60, 62, 42, 38, 74, 36]
    if doc.show_line_numbers:
        labels.insert(0, ("#", "center"))
        widths.insert(0, 24)
    widths[widths.index(0)] = WIDTH - sum(widths)
    rows: list[list[object]] = [head(pen, labels, white)]
    for n in range(len(doc.lines)):
        cell = cells(doc, n)
        row: list[object] = [pen(cell.line_no, align="center")] if cell.line_no else []
        row += [
            pen(cell.code) if cell.code else "",
            pen(cell.description),
            pen(cell.hsn, align="center") if cell.hsn else "",
            pen(cell.price, align="right"),
            pen(cell.qty, align="right"),
            pen(cell.unit, align="center"),
            pen(cell.amount, align="right"),
            pen(cell.rate, align="right"),
        ]
        rows.append(row)
    items = grid(rows, widths, [*box, ("BACKGROUND", (0, 0), (-1, 0), HexColor(dark))], repeat=1)
    columns = totals_rows(doc, "₹ ", "Value of items", "{} ", "All GST", "Round off")
    total = (["Total due"], money(doc, "grand_total", doc.grand_total, "₹ "))
    share = [(WIDTH - 110) / len(columns)] * len(columns) + [110]
    totals = grid(
        [
            [*[pen(*label, size=7) for label, _ in columns], pen(*total[0], bold=True, size=7)],
            [*[pen(value) for _, value in columns], pen(total[1], bold=True, size=9.5)],
        ],
        share,
        [*box, ("BACKGROUND", (0, 0), (-1, 0), HexColor("#EEEEEE"))],
    )
    closing: list[Flowable] = [
        Spacer(1, 10),
        totals,
        Spacer(1, 6),
        pen(
            amount_in_words(doc.grand_total),
            ". Amounts in Indian rupees (",
            currency(doc, "₹"),
            ").",
        ),
        Spacer(1, 6),
        pen(f"Bankers: Demo Bank, {doc.account}, DEMO0000001", size=7),
    ]
    for note in note_parts(doc):
        closing += [Spacer(1, 6), pen(*note, size=7)]
    closing += [Spacer(1, 30), pen("Checked by / Authorised by", size=7)]
    return [
        *letterhead,
        Spacer(1, 12),
        meta,
        Spacer(1, 8),
        *receiver,
        Spacer(1, 10),
        items,
        KeepTogether(closing),
    ]


# ---- Invoice, eval: L08, written like a letter ----


def invoice_l08(doc: PrintedInvoice, log: Recorded) -> list[Flowable]:
    pen = Pen(log, 8.5)
    vendor = doc.vendor
    story: list[Flowable] = [
        pen(plain("vendor_name", vendor.name), bold=True, size=12),
        pen(vendor.address, size=7.5),
    ]
    contact: list[str | Value] = [f"{vendor.email}, {doc.phone}"]
    if vendor.gstin:
        contact = ["GSTIN ", plain("vendor_gstin", vendor.gstin), ", ", *contact]
    story += [
        pen(*contact, size=7.5),
        Spacer(1, 22),
        pen("Invoice No. ", plain("document_number", doc.number), bold=True),
        pen("Invoice date: ", invoice_date(doc, long_date)),
    ]
    if doc.due:
        story.append(pen("Please pay by: ", iso_value("due_date", doc.due, long_date)))
    if order := order_in_header(doc):
        story.append(pen("Your purchase order: ", order))
    story += [
        Spacer(1, 16),
        pen("To: ", plain("buyer_name", BUYER.name)),
        pen(BUYER.address),
        pen("GSTIN ", plain("buyer_gstin", BUYER.gstin), ", place of supply ", place_of_supply()),
        Spacer(1, 16),
        pen("We thank you for your order and invoice you as follows:"),
        Spacer(1, 8),
    ]
    labels: list[tuple[str, Align]] = [
        ("Quantity", "right"),
        ("", "left"),
        ("Description", "left"),
        ("Reference", "left"),
        ("HSN/SAC", "left"),
        ("GST", "right"),
        ("Each", "right"),
    ]
    widths = [56.0, 40, WIDTH - 422, 78, 64, 40, 68, 76]
    if not doc.show_item_codes:
        del labels[3], widths[3]
        widths[2] += 78
    rows: list[list[object]] = [
        [
            *head(pen, labels),
            pen("Amount, ", currency(doc, "Rs."), bold=True, align="right"),
        ]
    ]
    for n in range(len(doc.lines)):
        cell = cells(doc, n)
        text = [cell.line_no, ". ", cell.description] if cell.line_no else [cell.description]
        row: list[object] = [
            pen(cell.qty, align="right"),
            pen(cell.unit),
            pen(*text),
            pen(cell.hsn) if cell.hsn else "",
            pen(cell.rate, align="right"),
            pen(cell.price, align="right"),
            pen(cell.amount, align="right"),
        ]
        if cell.code:
            row.insert(3, pen(cell.code))
        rows.append(row)
    items = grid(
        rows,
        widths,
        [("LINEBELOW", (0, 0), (-1, 0), 0.4, BLACK), *tight(4)],
        repeat=1,
    )
    closing: list[Flowable] = [Spacer(1, 12)]
    closing += [
        pen(*label, ": ", value, align="right")
        for label, value in totals_rows(
            doc, "Rs. ", "Value before tax", "Add {} at ", None, "Rounding adjustment"
        )
    ]
    closing += [
        Spacer(1, 4),
        pen(
            "Total payable: ",
            money(doc, "grand_total", doc.grand_total, "Rs. "),
            bold=True,
            size=10,
            align="right",
        ),
        Spacer(1, 16),
    ]
    if doc.tax_inclusive:
        closing += [pen("All prices above are inclusive of GST."), Spacer(1, 6)]
    for note in note_parts(doc):
        closing += [pen(*note), Spacer(1, 6)]
    closing += [
        pen(f"Kindly remit to Demo Bank, account {doc.account}, IFSC DEMO0000001."),
        Spacer(1, 16),
        pen("Yours faithfully,"),
        Spacer(1, 26),
        pen(f"For {vendor.name}"),
    ]
    return [*story, items, KeepTogether(closing)]


# ---- Purchase order, goods receipt and credit note, eval ----


def order_p02(doc: PrintedOrder, log: Recorded) -> list[Flowable]:
    pen, navy, white = Pen(log, 7.5), "#1B2A49", "#FFFFFF"
    vendor = doc.vendor
    band = grid(
        [
            [
                pen("Purchase order", bold=True, size=15, color=white),
                pen(
                    plain("document_number", doc.number),
                    bold=True,
                    size=13,
                    color=white,
                    align="right",
                ),
            ]
        ],
        [WIDTH / 2, WIDTH / 2],
        [("BACKGROUND", (0, 0), (-1, -1), HexColor(navy)), *tight(8)],
    )
    issued = iso_value("document_date", doc.date, long_date)
    parties = grid(
        [
            [
                [
                    pen("Vendor", size=6.5),
                    pen(plain("vendor_name", vendor.name), bold=True, size=9),
                    pen(vendor.address),
                    pen("GSTIN: ", plain("vendor_gstin", vendor.gstin)),
                ],
                [
                    pen("Issued by", size=6.5),
                    pen(plain("buyer_name", BUYER.name), bold=True, size=9),
                    pen(BUYER.address),
                    pen("GSTIN: ", plain("buyer_gstin", BUYER.gstin)),
                    pen("Order date: ", issued),
                ],
            ]
        ],
        [WIDTH / 2, WIDTH / 2],
        [],
    )
    discounts = has_discounts(doc)
    labels: list[tuple[str, Align]] = [
        ("Pos", "left"),
        ("Material / service", "left"),
        ("Category", "left"),
        ("HSN/SAC", "left"),
        ("Order qty", "right"),
        ("UoM", "left"),
        ("Net price", "right"),
        ("GST", "right"),
    ]
    widths = [28.0, 0, 52, 58, 42, 36, 62, 36, 78]
    if discounts:
        labels.insert(7, ("Discount", "right"))
        widths.insert(7, 56)
    widths[1] = WIDTH - sum(widths)
    rupees = Value("currency", "₹", "INR")
    rows: list[list[object]] = [
        [*head(pen, labels), pen("Value (", rupees, ")", bold=True, align="right")]
    ]
    for n, line in enumerate(doc.lines):
        at, item = f"lines.{n}.", line.item
        row: list[object] = [
            pen(plain(at + "line_no", str(n + 1))),
            [
                pen(plain(at + "description", item.description)),
                pen(plain(at + "item_code", item.code), size=6.5, color="#444444"),
            ],
            pen(Value(at + "goods_or_service", item.kind.upper(), item.kind), size=7),
            pen(plain(at + "hsn_sac", item.hsn)),
            pen(plain(at + "qty", f"{line.qty:f}"), align="right"),
            pen(plain(at + "unit", item.unit)),
            pen(amount(at + "unit_price", line.price), align="right"),
            pen(percent(at + "tax_rate", line.rate), align="right"),
            pen(amount(at + "amount", line.amount), align="right"),
        ]
        if discounts:
            has_one = line.discount is not None
            row.insert(
                7,
                pen(amount(at + "discount", line.discount or Decimal(0)), align="right")
                if has_one
                else "",
            )
        rows.append(row)
    items = grid(
        rows,
        widths,
        [
            ("LINEBELOW", (0, 0), (-1, 0), 1, HexColor(navy)),
            ("LINEBELOW", (0, 1), (-1, -1), 0.3, HexColor("#AAAAAA")),
        ],
        repeat=1,
    )
    figures: Sequence[tuple[str, Value]] = (
        []
        if doc.tax_inclusive
        else [
            ("Net value", amount("subtotal", doc.subtotal, "₹ ")),
            ("GST", amount("tax_total", doc.tax_total, "₹ ")),
        ]
    )
    totals = [pen(f"{label}  ", value, align="right") for label, value in figures]
    totals.append(
        pen(
            "Order total  ",
            amount("grand_total", doc.grand_total, "₹ "),
            bold=True,
            size=9,
            align="right",
        )
    )
    prices = "Prices are inclusive of GST. " if doc.tax_inclusive else ""
    return [
        band,
        Spacer(1, 8),
        parties,
        Spacer(1, 12),
        items,
        Spacer(1, 8),
        KeepTogether(
            [
                *totals,
                Spacer(1, 14),
                pen(
                    f"{prices}GOODS lines are paid only for quantities accepted by our "
                    "warehouse. SERVICE lines need no goods receipt. Payment terms: 30 days.",
                    size=7,
                ),
                Spacer(1, 26),
                pen("Procurement Officer, Northline"),
            ]
        ),
    ]


def receipt_g02(doc: PrintedReceipt, log: Recorded) -> list[Flowable]:
    pen = Pen(log, 8)
    vendor, receipt = doc.vendor, doc.receipt
    received_on = iso_value("document_date", receipt.date, long_date)
    top = grid(
        [
            [
                [
                    pen("Material receipt", bold=True, size=15),
                    pen("Northline Industrial Supplies, central warehouse"),
                ],
                [
                    pen(
                        plain("document_number", receipt.number), bold=True, size=13, align="right"
                    ),
                    pen("Received on ", received_on, align="right"),
                ],
            ]
        ],
        [WIDTH - 220, 220],
        [("LINEBELOW", (0, 0), (-1, -1), 1.5, BLACK), *no_side_padding(), *tight(6)],
    )
    rows: list[list[object]] = [
        head(
            pen,
            [
                ("Code", "left"),
                ("Description", "left"),
                ("UoM", "left"),
                ("Delivered", "right"),
                ("Accepted", "right"),
                ("Rejected", "right"),
                ("PO pos", "right"),
            ],
        )
    ]
    for n, (po_line, received, rejected) in enumerate(receipt.rows):
        at, item = f"lines.{n}.", doc.items[po_line - 1]
        accepted = Decimal(received) - Decimal(rejected)
        rows.append(
            [
                pen(plain(at + "item_code", item.code)),
                pen(plain(at + "description", item.description)),
                pen(plain(at + "unit", item.unit)),
                pen(plain(at + "received_qty", received), align="right"),
                pen(plain(at + "accepted_qty", f"{accepted:f}"), bold=True, align="right"),
                pen(plain(at + "rejected_qty", rejected), align="right"),
                pen(plain(at + "line_no", str(po_line)), align="right"),
            ]
        )
    items = grid(
        rows,
        [80, WIDTH - 346, 38, 58, 60, 60, 50],
        [
            ("BACKGROUND", (0, 0), (-1, 0), HexColor("#E6E6E6")),
            ("LINEBELOW", (0, 1), (-1, -1), 0.3, HexColor("#AAAAAA")),
        ],
        repeat=1,
    )
    return [
        top,
        Spacer(1, 8),
        pen("Purchase order: ", plain("po_reference", doc.order_number)),
        pen(
            "Delivered by: ",
            plain("vendor_name", vendor.name),
            ", GSTIN ",
            plain("vendor_gstin", vendor.gstin),
        ),
        pen(f"Transport: {doc.vehicle}"),
        Spacer(1, 10),
        items,
        KeepTogether([Spacer(1, 36), pen("Signed: Warehouse In-charge / Quality check")]),
    ]


def credit_note(doc: PrintedCreditNote, log: Recorded) -> list[Flowable]:
    pen = Pen(log, 8)
    vendor, line = doc.vendor, doc.line
    box: Style = [("GRID", (0, 0), (-1, -1), 0.5, HexColor("#666666"))]
    issued = iso_value("document_date", doc.date, long_date)
    values: list[tuple[str, Align, Value]] = [
        ("Code", "left", plain("lines.0.item_code", line.item.code)),
        ("Description", "left", plain("lines.0.description", line.item.description)),
        ("Qty", "right", plain("lines.0.qty", f"{line.qty:f}")),
        ("Unit", "left", plain("lines.0.unit", line.item.unit)),
        ("Rate", "right", amount("lines.0.unit_price", line.price)),
        ("Value", "right", amount("lines.0.amount", line.amount)),
    ]
    items = grid(
        [
            head(pen, [(label, align) for label, align, _ in values]),
            [pen(value, align=align) for _, align, value in values],
        ],
        [76, WIDTH - 306, 44, 44, 66, 76],
        box,
    )
    taxes = [
        pen(
            f"{name} ",
            percent(f"{name.lower()}_rate", rate),
            "  ",
            amount(name.lower(), value, "₹ "),
            align="right",
        )
        for name, rate, value in doc.taxes
    ]
    return [
        pen(plain("vendor_name", vendor.name), bold=True, size=15, align="right"),
        pen(vendor.address, align="right"),
        pen("GSTIN - ", plain("vendor_gstin", vendor.gstin), align="right"),
        Spacer(1, 14),
        pen("Credit note", bold=True, size=13),
        pen("No. ", plain("document_number", doc.number)),
        pen("Date: ", issued),
        pen("For our invoice ", plain("invoice_reference", doc.invoice_number)),
        Spacer(1, 10),
        pen("Issued to ", plain("buyer_name", BUYER.name)),
        pen("GSTIN - ", plain("buyer_gstin", BUYER.gstin)),
        Spacer(1, 12),
        items,
        Spacer(1, 8),
        *taxes,
        pen(
            "Total credit  ",
            amount("grand_total", doc.grand_total, "₹ "),
            bold=True,
            align="right",
        ),
        Spacer(1, 14),
        pen("Reason: material rejected at the customer's inspection."),
        Spacer(1, 30),
        pen(f"For {vendor.name}"),
    ]
