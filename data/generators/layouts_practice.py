"""Layouts for the practice sets H01 to H07, drawn from what Indian GST invoices often look like:
wrapped descriptions, an item code under the description, quantity and unit in one cell, a rupee
sign in every cell, discounts, two header lines, notes under a row, and no item code at all."""

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from reportlab.lib.colors import HexColor
from reportlab.platypus import Flowable, KeepTogether, Spacer

from .cases_practice import BUYER, PracticeSet
from .layouts import Style, grid
from .render import WIDTH, Align, Pen, Recorded, Value

LINE = HexColor("#444444")
PALE = HexColor("#E9E9E9")
BOXED: Style = [("GRID", (0, 0), (-1, -1), 0.5, LINE)]
NONE: Style = []


def normal(field: str, raw: str) -> str:
    """The plain value of a printed text. Dates are typed twice instead."""
    name = field.rsplit(".", 1)[-1]
    if name == "place_of_supply":
        return "03"
    if name == "currency":
        return "INR"
    if name == "unit":
        return raw.upper()
    if name == "goods_or_service":
        return raw.lower()
    if name in NUMBERS:
        return raw.replace("₹", "").replace(",", "").replace("%", "").strip()
    return raw


NUMBERS = {
    "qty", "unit_price", "discount", "tax_rate", "amount", "received_qty", "rejected_qty",
    "accepted_qty", "subtotal", "tax_total", "grand_total", "cgst", "sgst", "igst", "cgst_rate",
    "sgst_rate", "igst_rate",
}  # fmt: skip
NOT_ASKED = {"address", "phone", "buyer_address", "note", "row_tax", "row_total", "half_rate",
             "half_tax"}  # fmt: skip


class Writer:
    """Turns "GSTIN: {vendor_gstin}" into text, and records the value where it is printed."""

    def __init__(self, log: Recorded, size: float, values: Mapping[str, str]) -> None:
        self.pen, self.values = Pen(log, size), values

    def __call__(self, template: str, *, at: str = "", **style: Any) -> Flowable:
        parts: list[str | Value] = []
        for part in re.split(r"(\{\w+\})", template):
            name = part[1:-1]
            if not part.startswith("{"):
                parts += [part] if part else []
            elif name in NOT_ASKED:
                parts.append(self.values[at + name])
            else:
                raw = self.values[at + name]
                iso = self.values.get(f"{at}{name}_iso")
                parts.append(Value(at + name, raw, iso or normal(name, raw)))
        return self.pen(*parts, **style)


@dataclass(frozen=True)
class Column:
    label: str
    width: float  # 0: what is left of the page
    align: Align
    lines: tuple[str, ...]  # printed under each other in one cell
    group: str = ""  # a second header line above neighbouring columns


def items(
    write: Writer,
    count: int,
    columns: Sequence[Column],
    style: Style,
    *,
    middle: bool = False,
    notes: bool = False,
) -> Flowable:
    widths = [column.width for column in columns]
    widths[widths.index(0)] = WIDTH - sum(widths)
    rows: list[list[Any]] = []
    looks: Style = [
        *style,
        *[(f"{side}PADDING", (0, 0), (-1, -1), 3) for side in ("LEFT", "RIGHT")],
    ]
    if any(column.group for column in columns):
        rows.append(["" for _ in columns])
        first = 0
        while first < len(columns):
            last = first
            while last + 1 < len(columns) and columns[last + 1].group == columns[first].group:
                last += 1
            if columns[first].group:
                rows[0][first] = write(columns[first].group, bold=True, align="center")
                looks.append(("SPAN", (first, 0), (last, 0)))
            first = last + 1
    rows.append([write(c.label, bold=True, align=c.align) for c in columns])
    looks.append(("BACKGROUND", (0, 0), (-1, len(rows) - 1), PALE))
    for n in range(count):
        at = f"lines.{n}."
        rows.append(
            [
                [
                    write(line, at=at, align=c.align, size=None if k == 0 else write.pen.size - 0.5)
                    for k, line in enumerate(c.lines)
                    if all(at + name in write.values for name in re.findall(r"\{(\w+)\}", line))
                ]
                for c in columns
            ]
        )
        if middle:
            looks.append(("VALIGN", (0, len(rows) - 1), (-1, len(rows) - 1), "MIDDLE"))
        if notes and at + "note" in write.values:
            place = next(k for k, c in enumerate(columns) if "{description}" in c.lines)
            note: list[Any] = ["" for _ in columns]
            note[place] = write("{note}", at=at, size=write.pen.size - 1)
            rows.append(note)
            looks += [
                ("SPAN", (place, len(rows) - 1), (-1, len(rows) - 1)),
                ("TOPPADDING", (0, len(rows) - 1), (-1, len(rows) - 1), 0),
            ]
    return grid(rows, widths, looks)


def totals(
    write: Writer,
    lines: Sequence[tuple[str, str]],
    style: Style,
    side: Literal["LEFT", "RIGHT"] = "RIGHT",
) -> Flowable:
    rows = [
        [write(label, bold=n == len(lines) - 1), write(value, align="right", bold=True)]
        for n, (label, value) in enumerate(lines)
    ]
    table = grid(rows, [130, 90], style)
    table.hAlign = side
    return table


Story = list[Flowable]
Draw = Callable[[Writer, int], Story]


# ---- Invoices ----


def invoice_h01(w: Writer, count: int) -> Story:
    """Boxed. Narrow descriptions, the item code under them, "400 NOS" in one cell."""
    half = WIDTH / 2
    return [
        w("{vendor_name}", bold=True, size=13, align="center"),
        w("{address}  |  Ph. {phone}", align="center"),
        w("GSTIN: {vendor_gstin}", bold=True, align="center"),
        Spacer(1, 6),
        w("TAX INVOICE", bold=True, size=11, align="center"),
        Spacer(1, 4),
        grid(
            [
                [w("Invoice No: {document_number}"), w("Invoice Date: {document_date}")],
                [w("Your PO No: {po_reference}"), w("Payment due by: {due_date}")],
                [w("Place of Supply: {place_of_supply}"), w("Currency: {currency}")],
                [
                    [w("Buyer", bold=True), w("{buyer_name}"), w("{buyer_address}")],
                    [w("Buyer's GSTIN", bold=True), w("{buyer_gstin}")],
                ],
            ],
            [half, half],
            BOXED,
        ),
        items(
            w,
            count,
            [
                Column("Sr.", 26, "center", ("{line_no}",)),
                Column("Description of Goods", 0, "left", ("{description}", "{item_code}")),
                Column("HSN Code", 66, "center", ("{hsn_sac}",)),
                Column("GST Rate", 48, "right", ("{tax_rate}",)),
                Column("Quantity", 70, "right", ("{qty} {unit}",)),
                Column("Rate", 66, "right", ("{unit_price}",)),
                Column("Amount", 78, "right", ("{amount}",)),
            ],
            BOXED,
        ),
        totals(
            w,
            [
                ("Taxable Amount", "{subtotal}"),
                ("Add: CGST @ {cgst_rate}", "{cgst}"),
                ("Add: SGST @ {sgst_rate}", "{sgst}"),
                ("Total GST", "{tax_total}"),
                ("Invoice Total", "{grand_total}"),
            ],
            BOXED,
        ),
        Spacer(1, 10),
        w("Rupees Seventeen Thousand Five Hundred Thirty Four and Eighty Paise Only"),
        Spacer(1, 30),
        w("Authorised Signatory", align="right"),
    ]


def invoice_h02(w: Writer, count: int) -> Story:
    """A rupee sign in every cell, a discount column, numbers in the middle of tall rows."""
    return [
        grid(
            [
                [
                    [
                        w("{vendor_name}", bold=True, size=12),
                        w("{address}"),
                        w("GST Reg. No. {vendor_gstin}"),
                    ],
                    [
                        w("Tax Invoice", bold=True, size=15, align="right"),
                        w("No. {document_number}", align="right"),
                        w("{document_date}", align="right"),
                    ],
                ]
            ],
            [WIDTH - 200, 200],
            [("LINEBELOW", (0, 0), (-1, -1), 2, LINE)],
        ),
        Spacer(1, 8),
        w("To: {buyer_name}", bold=True),
        w("{buyer_address}"),
        w("GSTIN {buyer_gstin}   State: {place_of_supply}"),
        w("Order ref: {po_reference}"),
        Spacer(1, 8),
        items(
            w,
            count,
            [
                Column("No", 22, "left", ("{line_no}",)),
                Column("Part No.", 72, "left", ("{item_code}",)),
                Column("Item", 0, "left", ("{description}",)),
                Column("HSN", 52, "left", ("{hsn_sac}",)),
                Column("Qty", 30, "right", ("{qty}",)),
                Column("UOM", 32, "left", ("{unit}",)),
                Column("Rate", 60, "right", ("{unit_price}",)),
                Column("Discount", 54, "right", ("{discount}",)),
                Column("GST", 32, "right", ("{tax_rate}",)),
                Column("Net value", 66, "right", ("{amount}",)),
            ],
            [("LINEBELOW", (0, 0), (-1, -1), 0.4, LINE)],
            middle=True,
        ),
        Spacer(1, 6),
        totals(
            w,
            [
                ("Net value of goods", "{subtotal}"),
                ("IGST {igst_rate}", "{igst}"),
                ("Amount due", "{grand_total}"),
            ],
            NONE,
        ),
        Spacer(1, 12),
        w("All prices in {currency}. Goods once sold are not taken back. Ph. {phone}", size=7),
    ]


def invoice_h03(w: Writer, count: int) -> Story:
    """Two header lines, tax and total in each row, a batch or serial number under each row."""
    quarter = WIDTH / 4
    return [
        w("INVOICE CUM CHALLAN", bold=True, size=11),
        Spacer(1, 4),
        grid(
            [
                [w(x, size=7) for x in ("Invoice No.", "Date", "Buyer's PO", "Due on")],
                [
                    w(x, bold=True)
                    for x in (
                        "{document_number}",
                        "{document_date}",
                        "{po_reference}",
                        "{due_date}",
                    )
                ],
            ],
            [quarter] * 4,
            [("BOX", (0, 0), (-1, -1), 0.8, LINE)],
        ),
        Spacer(1, 6),
        grid(
            [
                [
                    [
                        w("Sold by", size=7),
                        w("{vendor_name}", bold=True),
                        w("{address}"),
                        w("GSTIN/UIN {vendor_gstin}"),
                    ],
                    [
                        w("Sold to", size=7),
                        w("{buyer_name}", bold=True),
                        w("{buyer_address}"),
                        w("GSTIN/UIN {buyer_gstin}"),
                        w("Place of supply {place_of_supply}"),
                    ],
                ]
            ],
            [WIDTH / 2, WIDTH / 2],
            [("BOX", (0, 0), (-1, -1), 0.8, LINE)],
        ),
        items(
            w,
            count,
            [
                Column("S.N.", 28, "left", ("{line_no}",)),
                Column("Particulars", 0, "left", ("{description}",)),
                Column("HSN", 54, "left", ("{hsn_sac}",)),
                Column("Nos", 34, "right", ("{qty}",), "Quantity"),
                Column("Unit", 34, "left", ("{unit}",), "Quantity"),
                Column("Rate", 52, "right", ("{unit_price}",), "Value ({currency})"),
                Column("Taxable", 60, "right", ("{amount}",), "Value ({currency})"),
                Column("%", 32, "right", ("{tax_rate}",), "IGST"),
                Column("Tax", 52, "right", ("{row_tax}",), "IGST"),
                Column("Total", 60, "right", ("{row_total}",)),
            ],
            [("BOX", (0, 0), (-1, -1), 0.8, LINE), ("LINEAFTER", (0, 0), (-2, -1), 0.3, LINE)],
            notes=True,
        ),
        totals(
            w,
            [
                ("Total taxable value", "{subtotal}"),
                ("IGST @{igst_rate}", "{igst}"),
                ("Total invoice value", "{grand_total}"),
            ],
            [("BOX", (0, 0), (-1, -1), 0.8, LINE)],
        ),
        Spacer(1, 20),
        w("Certified that the particulars given above are true. Tel. {phone}", size=7),
    ]


def invoice_h04(w: Writer, count: int) -> Story:
    """One row, no item code, a description over several lines, a discount."""
    return [
        w("{vendor_name}", bold=True, size=15),
        w("{address}. Phone {phone}. GSTIN {vendor_gstin}", size=7.5),
        Spacer(1, 10),
        w("Tax invoice {document_number} dated {document_date}", bold=True, size=10),
        w("Against purchase order {po_reference}. Please pay by {due_date}."),
        Spacer(1, 8),
        w("Customer: {buyer_name}, {buyer_address}"),
        w("Customer GSTIN: {buyer_gstin}"),
        w("Place of supply: {place_of_supply}"),
        Spacer(1, 8),
        items(
            w,
            count,
            [
                Column("#", 20, "left", ("{line_no}",)),
                Column("Goods", 0, "left", ("{description}",)),
                Column("HSN", 56, "left", ("{hsn_sac}",)),
                Column("Qty", 52, "right", ("{qty} {unit}",)),
                Column("Price", 64, "right", ("{unit_price}",)),
                Column("Less discount", 74, "right", ("{discount}",)),
                Column("GST %", 38, "right", ("{tax_rate}",)),
                Column("Value", 72, "right", ("{amount}",)),
            ],
            [("LINEABOVE", (0, 0), (-1, 0), 1, LINE), ("LINEBELOW", (0, -1), (-1, -1), 1, LINE)],
        ),
        Spacer(1, 6),
        totals(
            w,
            [
                ("Value after discount", "{subtotal}"),
                ("Integrated tax {igst_rate}", "{igst}"),
                ("Total payable ({currency})", "{grand_total}"),
            ],
            NONE,
        ),
    ]


def invoice_h05(w: Writer, count: int) -> Story:
    """CGST and SGST columns in each row under two header lines, the code under the description."""
    third = WIDTH / 3
    return [
        grid(
            [
                [
                    [
                        w("Original for recipient", size=7),
                        w("TAX INVOICE", bold=True, size=14),
                    ],
                    [w("{vendor_name}", bold=True, size=11, align="right")],
                ]
            ],
            [WIDTH / 2, WIDTH / 2],
            NONE,
        ),
        grid(
            [
                [
                    [
                        w("Seller's details", bold=True),
                        w("{address}"),
                        w("GSTIN {vendor_gstin}"),
                        w("Mob. {phone}"),
                    ],
                    [
                        w("Bill to / Ship to", bold=True),
                        w("{buyer_name}"),
                        w("{buyer_address}"),
                        w("GSTIN {buyer_gstin}"),
                    ],
                    [
                        w("Invoice no. {document_number}"),
                        w("Invoice date {document_date}"),
                        w("Due date {due_date}"),
                        w("PO {po_reference}"),
                        w("POS {place_of_supply}"),
                        w("Currency {currency}"),
                    ],
                ]
            ],
            [third] * 3,
            [("INNERGRID", (0, 0), (-1, -1), 0.4, LINE), ("BOX", (0, 0), (-1, -1), 0.4, LINE)],
        ),
        Spacer(1, 6),
        items(
            w,
            count,
            [
                Column("Sl", 20, "center", ("{line_no}",)),
                Column("Item", 0, "left", ("{description}", "Code: {item_code}")),
                Column("HSN / SAC", 50, "left", ("{hsn_sac}",)),
                Column("Qty", 46, "right", ("{qty} {unit}",)),
                Column("Rate", 52, "right", ("{unit_price}",)),
                Column("Taxable", 52, "right", ("{amount}",)),
                Column("Rate", 28, "right", ("{half_rate}",), "CGST"),
                Column("Amt", 48, "right", ("{half_tax}",), "CGST"),
                Column("Rate", 28, "right", ("{half_rate}",), "SGST"),
                Column("Amt", 48, "right", ("{half_tax}",), "SGST"),
                Column("Total", 54, "right", ("{row_total}",)),
            ],
            BOXED,
            middle=True,
        ),
        Spacer(1, 6),
        totals(
            w,
            [
                ("Taxable total", "{subtotal}"),
                ("CGST total", "{cgst}"),
                ("SGST total", "{sgst}"),
                ("Tax total", "{tax_total}"),
                ("Net payable", "{grand_total}"),
            ],
            [("LINEBELOW", (0, 0), (-1, -1), 0.3, LINE)],
        ),
    ]


def invoice_h06(w: Writer, count: int) -> Story:
    """No item code and no line numbers, the quantity first, serial numbers in the item's cell."""
    return [
        grid(
            [
                [
                    [w("INVOICE", bold=True, size=16), w("{document_number}", size=10)],
                    [
                        w("Issued {document_date}", align="right"),
                        w("For order {po_reference}", align="right"),
                    ],
                ]
            ],
            [WIDTH / 2, WIDTH / 2],
            [("BACKGROUND", (0, 0), (-1, -1), PALE)],
        ),
        Spacer(1, 6),
        w("From", size=7),
        w("{vendor_name}, {address}", bold=True),
        w("GSTIN {vendor_gstin}, phone {phone}"),
        Spacer(1, 4),
        w("For", size=7),
        w("{buyer_name}, {buyer_address}", bold=True),
        w("GSTIN {buyer_gstin}, place of supply {place_of_supply}"),
        Spacer(1, 8),
        items(
            w,
            count,
            [
                Column("Quantity", 50, "left", ("{qty} {unit}",)),
                Column("Goods supplied", 0, "left", ("{description}", "{note}")),
                Column("HSN", 56, "left", ("{hsn_sac}",)),
                Column("Unit price", 70, "right", ("{unit_price}",)),
                Column("Discount", 66, "right", ("{discount}",)),
                Column("Amount", 74, "right", ("{amount}",)),
                Column("IGST", 36, "right", ("{tax_rate}",)),
            ],
            [("LINEBELOW", (0, 0), (-1, 0), 1, LINE)],
        ),
        Spacer(1, 10),
        totals(
            w,
            [
                ("Goods value", "{subtotal}"),
                ("Plus IGST at {igst_rate}", "{igst}"),
                ("Please pay", "{grand_total}"),
            ],
            BOXED,
            "LEFT",
        ),
        Spacer(1, 8),
        w("All figures in {currency}.", size=7),
    ]


# ---- Orders and receipts ----


def invoice_h07(w: Writer, count: int) -> Story:
    """The amount before tax, the tax and the amount with tax in each row. Only the last one is
    called "Amount"."""
    return [
        w("{vendor_name}", bold=True, size=13),
        w("{address}, Ph. {phone}"),
        w("GSTIN: {vendor_gstin}"),
        Spacer(1, 8),
        w("TAX INVOICE", bold=True, size=11),
        w("Invoice No: {document_number}"),
        w("Invoice Date: {document_date}"),
        w("Due Date: {due_date}"),
        w("Your Order No: {po_reference}"),
        w("Place of Supply: {place_of_supply}"),
        w("Currency: {currency}"),
        Spacer(1, 6),
        w("Billed to: {buyer_name}", bold=True),
        w("{buyer_address}"),
        w("Buyer GSTIN: {buyer_gstin}"),
        Spacer(1, 8),
        items(
            w,
            count,
            [
                Column("Sr.", 24, "center", ("{line_no}",)),
                Column("Code", 62, "left", ("{item_code}",)),
                Column("Item", 0, "left", ("{description}",)),
                Column("HSN", 52, "left", ("{hsn_sac}",)),
                Column("Qty", 50, "right", ("{qty} {unit}",)),
                Column("Rate", 46, "right", ("{unit_price}",)),
                Column("Taxable", 58, "right", ("{amount}",)),
                Column("IGST %", 40, "right", ("{tax_rate}",)),
                Column("IGST", 50, "right", ("{row_tax}",)),
                Column("Amount", 58, "right", ("{row_total}",)),
            ],
            BOXED,
        ),
        totals(
            w,
            [
                ("Total before tax", "{subtotal}"),
                ("IGST @ {igst_rate}", "{igst}"),
                ("Grand Total", "{grand_total}"),
            ],
            BOXED,
        ),
    ]


def order(columns: Sequence[Column], style: Style, *, middle: bool = False) -> Draw:
    def draw(w: Writer, count: int) -> Story:
        return [
            w("{buyer_name}", bold=True, size=12),
            w("{buyer_address}   GSTIN {buyer_gstin}"),
            Spacer(1, 8),
            grid(
                [
                    [
                        [
                            w("Vendor", bold=True),
                            w("{vendor_name}"),
                            w("{address}"),
                            w("GSTIN {vendor_gstin}"),
                        ],
                        [
                            w("PURCHASE ORDER", bold=True, size=11),
                            w("Order No. {document_number}"),
                            w("Order date {document_date}"),
                            w("Currency {currency}"),
                        ],
                    ]
                ],
                [WIDTH / 2, WIDTH / 2],
                BOXED,
            ),
            Spacer(1, 8),
            items(w, count, columns, style, middle=middle),
            Spacer(1, 6),
            totals(
                w,
                [
                    ("Basic value", "{subtotal}"),
                    ("GST", "{tax_total}"),
                    ("Order total", "{grand_total}"),
                ],
                NONE,
            ),
            KeepTogether([Spacer(1, 20), w("Delivery at our warehouse. Payment in 30 days.")]),
        ]

    return draw


def receipt(columns: Sequence[Column], style: Style) -> Draw:
    def draw(w: Writer, count: int) -> Story:
        return [
            w("GOODS RECEIPT NOTE", bold=True, size=12),
            w("Northline central warehouse"),
            Spacer(1, 6),
            w("GRN No. {document_number}   Received on {document_date}"),
            w("Purchase order {po_reference}"),
            w("Supplier {vendor_name}"),
            w("Supplier GSTIN {vendor_gstin}"),
            Spacer(1, 8),
            items(w, count, columns, style),
            Spacer(1, 40),
            w("Stores                    Quality"),
        ]

    return draw


def exam_order(columns: Sequence[Column], style: Style, *, middle: bool = False) -> Draw:
    def draw(w: Writer, count: int) -> Story:
        third = WIDTH / 3
        return [
            w("ORDER FOR SUPPLY", bold=True, size=13, align="center"),
            Spacer(1, 6),
            grid(
                [
                    [w("Our order"), w("Dated"), w("Currency")],
                    [w("{document_number}"), w("{document_date}"), w("{currency}")],
                ],
                [third] * 3,
                BOXED,
            ),
            Spacer(1, 6),
            w("Supplier: {vendor_name}, {address}"),
            w("Supplier GSTIN: {vendor_gstin}"),
            w("Ordered by: {buyer_name}, {buyer_address}"),
            w("Our GSTIN: {buyer_gstin}"),
            Spacer(1, 8),
            items(w, count, columns, style, middle=middle),
            totals(
                w,
                [
                    ("Value before tax", "{subtotal}"),
                    ("Tax", "{tax_total}"),
                    ("Value with tax", "{grand_total}"),
                ],
                BOXED,
            ),
        ]

    return draw


def exam_receipt(columns: Sequence[Column], style: Style) -> Draw:
    def draw(w: Writer, count: int) -> Story:
        return [
            w("Material inward note", bold=True, size=13, align="center"),
            Spacer(1, 6),
            grid(
                [
                    [w("Note no."), w("{document_number}"), w("Order"), w("{po_reference}")],
                    [w("Date"), w("{document_date}"), w("GSTIN"), w("{vendor_gstin}")],
                    [w("Received from"), w("{vendor_name}"), "", ""],
                ],
                [80, WIDTH / 2 - 80, 80, WIDTH / 2 - 80],
                BOXED,
            ),
            items(w, count, columns, style),
        ]

    return draw


NO = Column("No.", 28, "center", ("{line_no}",))
CODE = Column("Item code", 76, "left", ("{item_code}",))
ITEM = Column("Item", 0, "left", ("{description}",))
ITEM_AND_CODE = Column("Item", 0, "left", ("{description}", "{item_code}"))
HSN = Column("HSN/SAC", 54, "left", ("{hsn_sac}",))
QTY = Column("Quantity", 60, "right", ("{qty} {unit}",))
PRICE = Column("Rate", 64, "right", ("{unit_price}",))
LESS = Column("Discount", 60, "right", ("{discount}",))
GST = Column("GST", 32, "right", ("{tax_rate}",))
AMOUNT = Column("Amount", 70, "right", ("{amount}",))
KIND = Column("Type", 44, "left", ("{goods_or_service}",))
RECEIVED = (
    Column("Unit", 34, "left", ("{unit}",)),
    Column("Received", 54, "right", ("{received_qty}",), "Quantity"),
    Column("Rejected", 54, "right", ("{rejected_qty}",), "Quantity"),
    Column("Accepted", 54, "right", ("{accepted_qty}",), "Quantity"),
)
RULED: Style = [("LINEBELOW", (0, 0), (-1, -1), 0.4, LINE)]

# set -> order, receipt, invoice
LAYOUTS: Mapping[str, tuple[Draw, Draw, Draw]] = {
    "H01": (
        order([NO, ITEM_AND_CODE, KIND, HSN, QTY, PRICE, GST, AMOUNT], BOXED),
        receipt([NO, ITEM_AND_CODE, *RECEIVED], BOXED),
        invoice_h01,
    ),
    "H02": (
        order([NO, CODE, ITEM, HSN, QTY, PRICE, LESS, GST, AMOUNT], RULED, middle=True),
        receipt([NO, CODE, ITEM, *RECEIVED], RULED),
        invoice_h02,
    ),
    "H03": (
        order([NO, ITEM, HSN, QTY, PRICE, GST, AMOUNT], BOXED),
        receipt([NO, ITEM, *RECEIVED], BOXED),
        invoice_h03,
    ),
    "H04": (
        order([NO, ITEM, HSN, QTY, PRICE, LESS, GST, AMOUNT], NONE),
        receipt([NO, ITEM, *RECEIVED], NONE),
        invoice_h04,
    ),
    "H05": (
        exam_order([KIND, NO, QTY, ITEM_AND_CODE, HSN, GST, PRICE, AMOUNT], RULED),
        exam_receipt([*RECEIVED, NO, ITEM_AND_CODE], RULED),
        invoice_h05,
    ),
    "H06": (
        exam_order([QTY, ITEM, HSN, PRICE, LESS, AMOUNT, GST], BOXED, middle=True),
        exam_receipt([ITEM, *RECEIVED], BOXED),
        invoice_h06,
    ),
    "H07": (
        order([NO, CODE, ITEM, KIND, HSN, QTY, PRICE, GST, AMOUNT], BOXED),
        receipt([NO, CODE, ITEM, *RECEIVED], BOXED),
        invoice_h07,
    ),
}


def values_of(case: PracticeSet, doc_type: str) -> tuple[dict[str, str], int]:
    """The typed values of one document, and its number of rows."""
    values = {**case.vendor, **BUYER}
    if doc_type == "goods_receipt":
        values |= {**case.receipt, "po_reference": case.order["document_number"]}
        rows = []
        for number, received, rejected, accepted in case.received:
            row = case.rows[number - 1]
            rows.append(
                {
                    **{k: row[k] for k in ("line_no", "item_code", "description", "unit")
                       if k in row},
                    "received_qty": received, "rejected_qty": rejected, "accepted_qty": accepted,
                }
            )  # fmt: skip
    else:
        rows = [dict(row) for row in case.rows]
        values |= case.totals
        values |= case.order if doc_type == "purchase_order" else case.invoice
        if doc_type == "invoice":
            values["po_reference"] = case.order["document_number"]
    for n, row in enumerate(rows):
        values |= {f"lines.{n}.{name}": raw for name, raw in row.items()}
    return values, len(rows)


def story(case: PracticeSet, doc_type: str, log: Recorded) -> Story:
    values, count = values_of(case, doc_type)
    draw = LAYOUTS[case.id][("purchase_order", "goods_receipt", "invoice").index(doc_type)]
    return draw(Writer(log, 8, values), count)
