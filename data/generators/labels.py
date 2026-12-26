"""Shorthand for writing the case sets by hand. Nothing here works out an outcome."""

from .model import Expected, Item, Line, Reason, Step

PO, INVOICE, GRN_1, GRN_2 = "po.pdf", "invoice.pdf", "grn-1.pdf", "grn-2.pdf"
EARLIER, LATER = "invoice-1.pdf", "invoice-2.pdf"  # when the set needs an earlier invoice
CREDIT_NOTE = "credit-note.pdf"

# Names that the policy doesn't have. They can still change.
_FLAG = "Flag name from docs/edge-cases.md {}; the policy only has {}."
PROVISIONAL_NAMES = {
    "ambiguous_date": _FLAG.format("EXT-02", "TRUST_GATE"),
    "ambiguous_amount": _FLAG.format("EXT-05", "TRUST_GATE"),
    "missing_gstin": _FLAG.format("EXT-08", "GSTIN_VALID and TRUST_GATE"),
    "repaired": _FLAG.format("EXT-09", "GSTIN_VALID and TRUST_GATE"),
    "invalid_gstin": _FLAG.format("EXT-10", "GSTIN_VALID and TRUST_GATE"),
    "missing_hsn": "Flag name from docs/edge-cases.md EXT-16; the policy has no rule for it.",
    "wrong_tax_head": _FLAG.format("TAX-07", "GST_HEAD"),
    "tax_rate_mismatch": _FLAG.format("TAX-08", "GST_RATE"),
    "tax_inclusive": "Flag name from docs/edge-cases.md TAX-09, also used as the reason code; "
    "the policy has no rule for tax-inclusive prices.",
    "po_not_found": "Flag name from docs/edge-cases.md REL-02; the policy only has the hold.",
    "type_mismatch": "Our name for the flag of docs/edge-cases.md DOC-12.",
    "suggested_pairing": "Our reason code for M3-09: a line paired by its description only.",
    "negative_quantity": "Our reason code for REL-14.",
}


def digital(
    *documents: str,
    outcome: str,
    lines: tuple[Line, ...],
    reasons: tuple[Reason, ...] = (),
    flags: tuple[str, ...] = (),
    marked_as: str = "not_marked",
    invoice: str = INVOICE,
) -> Step:
    """A digital file is read perfectly, so both expected outcomes are the same (policy §7)."""
    expected = Expected(outcome, lines, reasons, flags)
    return Step(documents, gold=expected, e2e=expected, marked_as=marked_as, invoice=invoice)


def goods(line: int, po_line: int, outcome: str, *grns: str) -> Line:
    return Line(line, po_line, "three_way", outcome, grns)


def service(line: int, outcome: str) -> Line:
    return Line(line, line, "two_way", outcome)


def matched_goods(line: int, po_line: int, *grns: str) -> Line:
    return goods(line, po_line, "MATCHED", *grns)


def matched_service(line: int) -> Line:
    return service(line, "MATCHED")


def not_compared(count: int) -> tuple[Line, ...]:
    """The lines of an invoice without a purchase order: nothing to compare them with."""
    return tuple(Line(n, None, None, None) for n in range(1, count + 1))


def job(code: str, description: str, sac: str, unit: str, price: str, qty: str) -> Item:
    return Item(code, description, sac, unit, price, qty, "service")


def review(rule: str | None = None, code: str | None = None, line: int | None = None) -> Reason:
    return Reason("NEEDS_REVIEW", rule=rule, code=code, line=line)


# An invoice whose GSTIN can't be trusted: the vendor is then only suggested (policy §3, E2).
UNTRUSTED_GSTIN = (review("GSTIN_VALID"), review("TRUST_GATE"), review(code="vendor_unconfirmed"))
