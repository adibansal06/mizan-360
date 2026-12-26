"""Draws every case set and writes the gold extractions and the manifest."""

import hashlib
import json
import random
from dataclasses import asdict
from decimal import Decimal
from functools import partial
from pathlib import Path
from typing import Any

from .cases import CASES, INVOICE, PO, PROVISIONAL_NAMES, SEED
from .layouts import (
    INVOICE_LAYOUTS,
    ORDER_TEMPLATES,
    RECEIPT_TEMPLATES,
    PrintedInvoice,
    PrintedLine,
    PrintedOrder,
    PrintedReceipt,
)
from .model import Case, Expected, money
from .parties import BUYER, VENDORS, Party
from .render import Recorded, register_fonts, write_pdf

Json = dict[str, Any]

# Field names follow docs/ARCHITECTURE.md F2, plus what the reconciliation rules need.
COMMON = ("vendor_name", "vendor_gstin", "buyer_name", "buyer_gstin")
TOTALS = ("subtotal", "discount", "tax_total", "grand_total")
FIELDS = {
    "invoice": (
        *COMMON,
        "document_number",
        "document_date",
        "due_date",
        "po_reference",
        "place_of_supply",
        "currency",
        *TOTALS,
        *(f"{head}{suffix}" for head in ("cgst", "sgst", "igst") for suffix in ("_rate", "")),
        "round_off",
    ),
    "purchase_order": (*COMMON, "document_number", "document_date", "currency", *TOTALS),
    "goods_receipt": (
        "vendor_name",
        "vendor_gstin",
        "document_number",
        "document_date",
        "po_reference",
    ),
}
PRICED_LINE = (
    "line_no",
    "item_code",
    "description",
    "hsn_sac",
    "qty",
    "unit",
    "unit_price",
    "discount",
    "tax_rate",
    "amount",
)
LINE_FIELDS = {
    "invoice": PRICED_LINE,
    "purchase_order": (*PRICED_LINE, "goods_or_service"),
    "goods_receipt": (
        "line_no",
        "item_code",
        "description",
        "unit",
        "received_qty",
        "rejected_qty",
        "accepted_qty",
    ),
}


def gold_extraction(doc_type: str, log: Recorded, pages: int, line_count: int) -> Json:
    left = dict(log)

    def field(name: str) -> Json:
        if name not in left:
            return {"value": None, "raw_text": None, "page": None, "null_reason": "not_present"}
        value, page = left.pop(name)
        return {
            "value": value.value,
            "raw_text": value.raw,
            "page": page,
            "null_reason": value.null_reason,
        }

    gold: Json = {"doc_type": doc_type, "pages": pages}
    gold |= {name: field(name) for name in FIELDS[doc_type]}
    if doc_type == "invoice":
        gold["extra_charges"] = []
    gold["lines"] = [
        {name: field(f"lines.{n}.{name}") for name in LINE_FIELDS[doc_type]}
        for n in range(line_count)
    ]
    if left:
        raise ValueError(f"printed but missing from the gold extraction: {sorted(left)}")
    return gold


def write_json(path: Path, content: Json) -> None:
    text = json.dumps(content, indent=2, ensure_ascii=False) + "\n"
    path.write_text(text, encoding="utf-8", newline="\n")


def taxes_for(
    vendor: Party, rate: int, subtotal: Decimal
) -> tuple[tuple[str, Decimal, Decimal], ...]:
    full = Decimal(rate)
    if vendor.state_code != BUYER.state_code:
        return (("IGST", full, money(subtotal * full / 100)),)
    half = full / 2
    tax = money(subtotal * half / 100)
    return (("CGST", half, tax), ("SGST", half, tax))


def print_line(case: Case, po_line: int, qty: str | None, price: str | None) -> PrintedLine:
    item = case.order.items[po_line - 1]
    quantity, unit_price = Decimal(qty or item.qty), Decimal(price or item.price)
    return PrintedLine(item, quantity, unit_price, money(quantity * unit_price))


def printed_order(case: Case) -> PrintedOrder:
    vendor = VENDORS[case.vendor]
    lines = tuple(print_line(case, n, None, None) for n in range(1, len(case.order.items) + 1))
    subtotal = sum((line.amount for line in lines), Decimal(0))
    tax = sum((amount for _, _, amount in taxes_for(vendor, case.rate, subtotal)), Decimal(0))
    order = case.order
    return PrintedOrder(
        vendor, order.number, order.date, lines, case.rate, subtotal, tax, subtotal + tax
    )


def printed_invoice(case: Case, details: dict[str, str]) -> PrintedInvoice:
    vendor, invoice = VENDORS[case.vendor], case.invoice
    lines = tuple(print_line(case, b.po_line, b.qty, b.price) for b in invoice.lines)
    subtotal = sum((line.amount for line in lines), Decimal(0))
    taxes = taxes_for(vendor, case.rate, subtotal)
    total = subtotal + sum((amount for _, _, amount in taxes), Decimal(0))
    return PrintedInvoice(
        vendor=vendor,
        number=invoice.number,
        date=invoice.date,
        due=invoice.due,
        date_as_printed=invoice.date_as_printed,
        po_number=case.order.number,
        lines=lines,
        show_line_numbers=invoice.show_line_numbers,
        notes=invoice.notes,
        rate=case.rate,
        subtotal=subtotal,
        taxes=taxes,
        grand_total=Decimal(invoice.grand_total) if invoice.grand_total else total,
        **details,
    )


def filler(case: Case) -> dict[str, str]:
    """Details that no rule looks at. The only thing the seed decides."""
    rng = random.Random(f"{SEED}:{case.id}")  # noqa: S311 - not used for security
    vehicle = f"XX {rng.randrange(1, 99):02d} T {rng.randrange(1000, 9999)}"
    goods = any(item.kind == "goods" for item in case.order.items)
    return {
        "phone": f"000-{rng.randrange(10**6, 10**7)}",  # no real number starts like this
        "account": f"0000{rng.randrange(10**7, 10**8)}",
        "vehicle": vehicle if goods else "Not applicable",
    }


def expected_json(expected: Expected) -> Json:
    content = asdict(expected)
    return {name: content[name] for name in ("outcome", "reasons", "flags", "lines")}


def build_case(case: Case, root: Path) -> Json:
    folder = root / case.id
    folder.mkdir(parents=True, exist_ok=True)
    vendor = VENDORS[case.vendor]
    details = filler(case)
    order_template = {"dev": "P01"}[case.split]
    receipt_template = {"dev": "G01"}[case.split]
    for registry, template in (
        (INVOICE_LAYOUTS, case.layout),
        (ORDER_TEMPLATES, order_template),
        (RECEIPT_TEMPLATES, receipt_template),
    ):
        if registry[template][0] != case.split:
            raise ValueError(f"{case.id}: {template} doesn't belong to the {case.split} split")

    order, invoice = printed_order(case), printed_invoice(case, details)
    documents = [
        (
            PO,
            "purchase_order",
            order.number,
            BUYER.name,
            len(order.lines),
            partial(ORDER_TEMPLATES[order_template][1], order),
        ),
        *(
            (
                receipt.file,
                "goods_receipt",
                receipt.number,
                BUYER.name,
                len(receipt.rows),
                partial(
                    RECEIPT_TEMPLATES[receipt_template][1],
                    PrintedReceipt(
                        vendor, order.number, case.order.items, receipt, details["vehicle"]
                    ),
                ),
            )
            for receipt in case.receipts
        ),
        (
            INVOICE,
            "invoice",
            invoice.number,
            vendor.name,
            len(invoice.lines),
            partial(INVOICE_LAYOUTS[case.layout][1], invoice),
        ),
    ]
    files = []
    for name, doc_type, number, author, line_count, story in documents:
        log, pages = write_pdf(folder / name, number, author, story, f"{author}   {number}")
        gold_name = name.replace(".pdf", ".gold.json")
        write_json(folder / gold_name, gold_extraction(doc_type, log, pages, line_count))
        for written in (name, gold_name):
            digest = hashlib.sha256((folder / written).read_bytes()).hexdigest()
            files.append({"name": written, "sha256": digest})

    return {
        "id": case.id,
        "split": case.split,
        "tier": "synthetic",
        "layout_family": case.layout,
        "po_template": order_template,
        "grn_template": receipt_template if case.receipts else None,
        "clean_baseline": case.clean_baseline,
        "edge_cases": list(case.edge_cases),
        "vendor": case.vendor,
        "invoice_under_test": INVOICE,
        "files": files,
        "steps": [
            {
                "step": n,
                "documents": list(step.documents),
                "invoice": step.invoice,
                "marked_as": step.marked_as,
                "gold": expected_json(step.gold),
                "e2e": expected_json(step.e2e),
            }
            for n, step in enumerate(case.steps, 1)
        ],
    }


def party_json(party: Party) -> Json:
    return {
        "id": party.id,
        "name": party.name,
        "address": party.address,
        "state_code": party.state_code,
        "gstin": party.gstin,
        "email": party.email,
    }


def build(root: Path) -> None:
    register_fonts()
    root.mkdir(parents=True, exist_ok=True)
    manifest: Json = {
        "seed": SEED,
        "buyer": party_json(BUYER),
        "vendors": [party_json(vendor) for vendor in VENDORS.values()],
        "templates": {
            "layout_family": {name: split for name, (split, _) in INVOICE_LAYOUTS.items()},
            "po_template": {name: split for name, (split, _) in ORDER_TEMPLATES.items()},
            "grn_template": {name: split for name, (split, _) in RECEIPT_TEMPLATES.items()},
        },
        "provisional_names": PROVISIONAL_NAMES,
        "cases": [build_case(case, root) for case in CASES],
    }
    write_json(root / "manifest.json", manifest)
