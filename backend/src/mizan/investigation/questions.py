"""One fixed question to the policies for each rule or reason code. Written by us, never by the AI
and never with a value from a document in it.

If a question misses its section, change its wording, not the limit of the search. The test
`test_investigation_questions.py` asks each of them, with stored embeddings.
"""

from collections.abc import Mapping

# Null: no section of the policies explains it. Then the explanation says that this is missing.
QUESTIONS: Mapping[str, str | None] = {
    # Rules
    "PRICE_VARIANCE": "How much may the unit price on the invoice differ from the unit price on the"
    " purchase order?",
    "QTY_VS_RECEIVED": "May an invoice bill a quantity beyond the accepted quantity on the goods"
    " receipts?",
    "QTY_VS_ORDERED": "How is the billed quantity of a service compared with the quantity on the"
    " purchase order?",
    "LINE_ARITHMETIC": "Must quantity times price, less any discount, give the line amount?",
    "TOTALS": "Must the lines, the tax, the round-off and the grand total add up?",
    "EXTRA_CHARGE": "What happens with freight, packing or another charge that is not on the"
    " purchase order?",
    "GST_RATE": "What happens when a GST rate on the invoice is wrong or differs?",
    "GST_HEAD": "When does an invoice carry CGST and SGST, and when IGST?",
    "GSTIN_VALID": "What happens when the GSTIN on an invoice is invalid?",
    "CURRENCY": "Must the currency of the invoice be the one on the purchase order?",
    "UNIT": "What happens when the unit of measure is different from the purchase order?",
    "VENDOR_CONSISTENCY": "Must the vendor on the invoice, the purchase order and the goods receipt"
    " be the same?",
    "DUPLICATE_HARD": "When is an invoice held as a duplicate?",
    "DUPLICATE_SOFT": "When does an invoice need review as a possible duplicate?",
    "TRUST_GATE": "What happens when an important value on the invoice is missing or can't be read"
    " with certainty?",
    "BUYER": None,
    # Codes without a rule of their own, or that need another question than their rule
    "value_needed": "What happens when an important value on the invoice is missing or can't be"
    " read with certainty?",
    "awaiting_receipt": "What happens with an invoice for goods that have no goods receipt yet?",
    "awaiting_classification": "What happens with an invoice without a valid purchase order?",
    "vendor_unconfirmed": "What happens with an invoice from a vendor that nobody has confirmed?",
    "goods_or_service_unknown": "How are goods matched, and how are services matched?",
    "earlier_invoice_unclear": "Are earlier invoices for the same purchase order added together?",
    "receipt_unclear": "Are all goods receipts for a purchase order added together?",
    "several_orders": None,
    "line_unpaired": None,
    "line_ambiguous": None,
    "line_conflict": None,
    "line_split": None,
    "quantity_not_positive": None,
    "no_lines": None,
    "checks_not_built": None,
}


def topic_of(rule: str | None, code: str | None) -> str | None:
    """The code says it more exactly than the rule, if it has a question of its own."""
    for name in (code, rule):
        if name in QUESTIONS:
            return name
    return None
