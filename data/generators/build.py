"""Draws every case set and writes the gold extractions and the manifest."""

import hashlib
import json
import random
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from decimal import Decimal
from functools import partial
from pathlib import Path
from typing import Any

from reportlab.platypus import Flowable

from .cases import CASES, SEED
from .cases_timing import TIMING_CASES
from .labels import PO, PROVISIONAL_NAMES
from .layouts import (
    PrintedCreditNote,
    PrintedInvoice,
    PrintedLine,
    PrintedOrder,
    PrintedReceipt,
)
from .layouts_eval import credit_note
from .model import Billed, Case, CreditNote, Expected, Invoice, money
from .parties import BUYER, OUTSIDE_MASTER, PARTIES, VENDORS, Party
from .render import Recorded, register_fonts, write_pdf
from .templates import INVOICE_LAYOUTS, ORDER_TEMPLATES, RECEIPT_TEMPLATES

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
    "credit_note": (
        *COMMON,
        "document_number",
        "document_date",
        "invoice_reference",
        "grand_total",
        *(f"{head}{suffix}" for head in ("cgst", "sgst", "igst") for suffix in ("_rate", "")),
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
    "credit_note": ("item_code", "description", "qty", "unit", "unit_price", "amount"),
}
ORDER_TEMPLATE = {"dev": "P01", "eval": "P02"}
RECEIPT_TEMPLATE = {"dev": "G01", "eval": "G02"}


def gold_extraction(
    doc_type: str, log: Recorded, pages: int, line_count: int, charge_count: int = 0
) -> Json:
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
        gold["extra_charges"] = [
            {name: field(f"extra_charges.{n}.{name}") for name in ("description", "amount")}
            for n in range(charge_count)
        ]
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
    vendor: Party, rate: int, taxable: Decimal, igst_by_mistake: bool = False
) -> tuple[tuple[str, Decimal, Decimal], ...]:
    full = Decimal(rate)
    if vendor.state_code != BUYER.state_code or igst_by_mistake:
        return (("IGST", full, money(taxable * full / 100)),)
    half = full / 2
    tax = money(taxable * half / 100)
    return (("CGST", half, tax), ("SGST", half, tax))


def tax_sum(taxes: tuple[tuple[str, Decimal, Decimal], ...]) -> Decimal:
    return sum((amount for _, _, amount in taxes), Decimal(0))


def print_line(case: Case, billed: Billed) -> PrintedLine:
    item = case.order.items[billed.po_line - 1]
    quantity, unit_price = Decimal(billed.qty or item.qty), Decimal(billed.price or item.price)
    discount = Decimal(item.discount) if item.discount else None
    amount = money(quantity * unit_price) - (discount or 0)
    return PrintedLine(
        replace(
            item,
            unit=billed.unit or item.unit,
            description=billed.description or item.description,
            hsn=item.hsn if billed.show_hsn else "",
        ),
        quantity,
        unit_price,
        Decimal(billed.amount) if billed.amount else amount,
        billed.rate or case.rate,
        discount,
    )


def printed_order(case: Case) -> PrintedOrder:
    vendor, order = PARTIES[case.vendor], case.order
    lines = tuple(print_line(case, Billed(n)) for n in range(1, len(order.items) + 1))
    subtotal = sum((line.amount for line in lines), Decimal(0))
    tax = Decimal(0) if case.tax_inclusive else tax_sum(taxes_for(vendor, case.rate, subtotal))
    return PrintedOrder(
        vendor,
        order.number,
        order.date,
        lines,
        case.rate,
        subtotal,
        tax,
        subtotal + tax,
        case.tax_inclusive,
    )


def printed_invoice(case: Case, invoice: Invoice, details: dict[str, str]) -> PrintedInvoice:
    vendor = PARTIES[invoice.billed_by or case.vendor]
    vendor = replace(vendor, name=invoice.vendor_name or vendor.name, printed_gstin=invoice.gstin)
    lines = tuple(print_line(case, billed) for billed in invoice.lines)
    subtotal = sum((line.amount for line in lines), Decimal(0))
    if invoice.subtotal:
        subtotal = Decimal(invoice.subtotal)
    charges = tuple((label, Decimal(value)) for label, value in invoice.charges)
    taxable = subtotal + sum((value for _, value in charges), Decimal(0))
    taxes = (
        () if case.tax_inclusive else taxes_for(vendor, case.rate, taxable, invoice.igst_by_mistake)
    )
    round_off = Decimal(invoice.round_off) if invoice.round_off else None
    total = taxable + tax_sum(taxes) + (round_off or 0)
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
        show_item_codes=invoice.show_item_codes,
        po_reference=invoice.po_reference,
        charges=charges,
        round_off=round_off,
        ambiguous_amount=invoice.ambiguous_amount,
        currency=invoice.currency,
        tax_inclusive=case.tax_inclusive,
        **details,
    )


def printed_credit_note(case: Case, note: CreditNote) -> PrintedCreditNote:
    vendor = PARTIES[case.vendor]
    line = print_line(case, Billed(note.po_line, qty=note.qty))
    taxes = taxes_for(vendor, case.rate, line.amount)
    return PrintedCreditNote(
        vendor,
        note.number,
        note.date,
        case.invoice.number,
        line,
        taxes,
        line.amount + tax_sum(taxes),
    )


def must_be_printed(invoice: PrintedInvoice) -> set[str]:
    """Parts that only some layouts can draw. Without this check, one could drop them silently."""
    names = {f"extra_charges.{n}.amount" for n in range(len(invoice.charges))}
    names |= {f"lines.{n}.discount" for n, x in enumerate(invoice.lines) if x.discount is not None}
    names |= {"grand_total"}
    if invoice.round_off is not None:
        names.add("round_off")
    if invoice.po_reference != "none":
        names.add("po_reference")
    return names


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


@dataclass(frozen=True)
class Document:
    file: str
    doc_type: str
    number: str
    author: str
    line_count: int
    story: Callable[[Recorded], list[Flowable]]
    charge_count: int = 0
    must_be_printed: frozenset[str] = frozenset()


def documents_of(case: Case) -> list[Document]:
    details = filler(case)
    order = printed_order(case)
    documents = []
    if case.order.issued:
        story = partial(ORDER_TEMPLATES[ORDER_TEMPLATE[case.split]][1], order)
        documents.append(
            Document(PO, "purchase_order", order.number, BUYER.name, len(order.lines), story)
        )
    for receipt in case.receipts:
        printed = PrintedReceipt(
            order.vendor, order.number, case.order.items, receipt, details["vehicle"]
        )
        documents.append(
            Document(
                receipt.file,
                "goods_receipt",
                receipt.number,
                BUYER.name,
                len(receipt.rows),
                partial(RECEIPT_TEMPLATES[RECEIPT_TEMPLATE[case.split]][1], printed),
            )
        )
    for billed in (case.earlier, case.invoice):
        if billed is None:
            continue
        invoice = printed_invoice(case, billed, details)
        documents.append(
            Document(
                billed.file,
                "invoice",
                invoice.number,
                invoice.vendor.name,
                len(invoice.lines),
                partial(INVOICE_LAYOUTS[case.layout][1], invoice),
                len(invoice.charges),
                frozenset(must_be_printed(invoice)),
            )
        )
    if case.credit_note:
        note = printed_credit_note(case, case.credit_note)
        documents.append(
            Document(
                case.credit_note.file,
                "credit_note",
                note.number,
                note.vendor.name,
                1,
                partial(credit_note, note),
            )
        )
    return documents


def write_documents(case: Case, folder: Path) -> dict[str, Json]:
    """Draw the PDFs of a case set. Returns the gold extraction of each."""
    folder.mkdir(parents=True, exist_ok=True)
    extractions = {}
    for doc in documents_of(case):
        running_text = f"{doc.author}   {doc.number}"
        log, pages = write_pdf(folder / doc.file, doc.number, doc.author, doc.story, running_text)
        if missing := doc.must_be_printed - log.keys():
            raise ValueError(f"{case.id}: {case.layout} doesn't print {sorted(missing)}")
        extractions[doc.file] = gold_extraction(
            doc.doc_type, log, pages, doc.line_count, doc.charge_count
        )
    return extractions


def build_timing(root: Path) -> dict[str, dict[str, Json]]:
    """Draw the timing sets: PDFs only. What they contain is returned for the tests, not written."""
    register_fonts()
    return {case.id: write_documents(case, root / case.id) for case in TIMING_CASES}


def build_case(case: Case, root: Path) -> Json:
    folder = root / case.id
    order_template = ORDER_TEMPLATE[case.split] if case.order.issued else None
    receipt_template = RECEIPT_TEMPLATE[case.split] if case.receipts else None
    if INVOICE_LAYOUTS[case.layout][0] != case.split:
        raise ValueError(f"{case.id}: {case.layout} doesn't belong to the {case.split} split")

    files = []
    for file, extraction in write_documents(case, folder).items():
        gold_name = file.replace(".pdf", ".gold.json")
        write_json(folder / gold_name, extraction)
        for written in (file, gold_name):
            digest = hashlib.sha256((folder / written).read_bytes()).hexdigest()
            files.append({"name": written, "sha256": digest})

    return {
        "id": case.id,
        "split": case.split,
        "tier": "synthetic",
        "layout_family": case.layout,
        "po_template": order_template,
        "grn_template": receipt_template,
        "clean_baseline": case.clean_baseline,
        "edge_cases": list(case.edge_cases),
        "vendor": case.vendor,
        "invoice_under_test": case.invoice.file,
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
        "extra_uploads": [asdict(upload) for upload in case.extra_uploads],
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
        "parties_outside_master": [party_json(party) for party in OUTSIDE_MASTER.values()],
        "templates": {
            "layout_family": {name: split for name, (split, _) in INVOICE_LAYOUTS.items()},
            "po_template": {name: split for name, (split, _) in ORDER_TEMPLATES.items()},
            "grn_template": {name: split for name, (split, _) in RECEIPT_TEMPLATES.items()},
        },
        "provisional_names": PROVISIONAL_NAMES,
        "cases": [build_case(case, root) for case in CASES],
    }
    write_json(root / "manifest.json", manifest)
