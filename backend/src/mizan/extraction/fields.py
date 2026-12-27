"""What we ask for on each type of document. The names are those of the gold files."""

from collections.abc import Collection, Mapping
from dataclasses import dataclass


@dataclass(frozen=True)
class Spec:
    """Field name -> kind of value (mizan.extraction.parse). `critical_*`: the trust gate's list,
    docs/RECONCILIATION_POLICY.md section 3."""

    header: Mapping[str, str]
    line: Mapping[str, str]
    critical_header: frozenset[str]
    critical_line: frozenset[str]
    has_charges: bool = False


_PARTIES = {
    "vendor_name": "text",
    "vendor_gstin": "gstin",
    "buyer_name": "text",
    "buyer_gstin": "gstin",
}
_TOTALS = {"subtotal": "money", "discount": "money", "tax_total": "money", "grand_total": "money"}
_LINE = {
    "line_no": "text",
    "item_code": "text",
    "description": "text",
    "hsn_sac": "text",
    "qty": "quantity",
    "unit": "unit",
    "unit_price": "price",
    "discount": "money",
    "tax_rate": "rate",
    "amount": "money",
}
_CRITICAL_LINE = frozenset({"qty", "unit_price", "amount"})
_CRITICAL_TOTALS = frozenset({"subtotal", "tax_total", "grand_total"})

TAX_HEADS = ("cgst", "sgst", "igst")

SPECS: Mapping[str, Spec] = {
    "invoice": Spec(
        header={
            **_PARTIES,
            "document_number": "text",
            "document_date": "date",
            "due_date": "date",
            "po_reference": "text",
            "place_of_supply": "place",
            "currency": "currency",
            **_TOTALS,
            "cgst_rate": "rate",
            "cgst": "money",
            "sgst_rate": "rate",
            "sgst": "money",
            "igst_rate": "rate",
            "igst": "money",
            "round_off": "money",
        },
        line=_LINE,
        critical_header=_CRITICAL_TOTALS
        | {"vendor_gstin", "document_number", "document_date", "po_reference"},
        critical_line=_CRITICAL_LINE,
        has_charges=True,
    ),
    "purchase_order": Spec(
        header={
            **_PARTIES,
            "document_number": "text",
            "document_date": "date",
            "currency": "currency",
            **_TOTALS,
        },
        line={**_LINE, "goods_or_service": "supply"},
        critical_header=_CRITICAL_TOTALS | {"vendor_gstin", "document_number", "document_date"},
        critical_line=_CRITICAL_LINE,
    ),
    "goods_receipt": Spec(
        header={
            "vendor_name": "text",
            "vendor_gstin": "gstin",
            "document_number": "text",
            "document_date": "date",
            "po_reference": "text",
        },
        line={
            "line_no": "text",
            "item_code": "text",
            "description": "text",
            "unit": "unit",
            "received_qty": "quantity",
            "rejected_qty": "quantity",
            "accepted_qty": "quantity",
        },
        critical_header=frozenset(
            {"vendor_gstin", "document_number", "document_date", "po_reference"}
        ),
        critical_line=frozenset({"received_qty", "accepted_qty"}),
    ),
}


def critical_header(doc_type: str, printed: Collection[str]) -> frozenset[str]:
    """`printed`: the fields that are on the document. Many invoices print each tax but no total
    tax. Then the taxes are what must be verified."""
    critical = SPECS[doc_type].critical_header
    heads = {name for name in TAX_HEADS if name in printed}
    if heads and "tax_total" not in printed:
        critical = (critical - {"tax_total"}) | heads
    return critical


def critical_cells(doc_type: str, kind: str) -> frozenset[str]:
    """`kind`: a line of the table, or another charge."""
    return SPECS[doc_type].critical_line if kind == "line" else frozenset({"amount"})


NUMERIC = frozenset({"money", "price", "quantity", "rate"})
