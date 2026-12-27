"""The five policy documents: the company knowledge that the investigation searches and cites.

The text is written by hand. The active policy must agree with docs/RECONCILIATION_POLICY.md, and
backend/tests/test_policy_documents.py compares its limits with the defaults in the code. Version 1
and the supply agreement hold made-up terms on purpose.

The search splits these documents at the headings: larger bold lines that start with a number.
"""

import hashlib
from dataclasses import dataclass
from datetime import date
from functools import partial
from pathlib import Path

from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import Flowable, KeepTogether, Spacer

from .build import Json, write_json
from .parties import BUYER, VENDORS
from .render import BOLD, LONG_MONTHS, REGULAR, Recorded, Text, register_fonts, write_pdf

LABEL = "Synthetic demo document"
AGREEMENT_VENDOR = VENDORS["V04"]
BODY = ParagraphStyle("body", fontName=REGULAR, fontSize=9.5, leading=14, spaceAfter=5)
BULLET = ParagraphStyle("bullet", parent=BODY, leftIndent=13, firstLineIndent=-9, spaceAfter=3)
HEADING = ParagraphStyle(
    "heading", fontName=BOLD, fontSize=12, leading=16, spaceBefore=9, spaceAfter=4
)
TITLE = ParagraphStyle("title", fontName=BOLD, fontSize=16, leading=21, spaceAfter=4)

# A heading and its paragraphs. A paragraph that starts with "- " is printed as a bullet.
Section = tuple[str, tuple[str, ...]]


@dataclass(frozen=True)
class PolicyDocument:
    file: str
    title: str
    kind: str
    version: int
    effective_from: date
    sections: tuple[Section, ...]
    effective_to: date | None = None
    is_active: bool = True
    status: str = ""  # printed under the title and at the foot of every page
    vendor: str | None = None


POLICY_V2: tuple[Section, ...] = (
    (
        "Purpose and scope",
        (
            "This policy explains how Northline checks a supplier invoice before it is paid, and "
            "who decides when something is wrong.",
            "This version applies to every invoice checked from 1 April 2026, whatever the date "
            "printed on the invoice.",
            "The limits set in Mizan are the ones in force. This document explains them.",
            "A Finance Manager or an Admin can change a limit in the settings, with a reason. A "
            "new limit applies only to checks made after the change. Every result shows the limit "
            "that was used. The policy version shown on a result is the version of those "
            "settings, not of this document.",
        ),
    ),
    (
        "How an invoice is matched",
        (
            "Goods are matched three ways: the invoice, the purchase order and the quantity "
            "accepted on the goods receipts must agree. Services are matched two ways: the invoice "
            "and the purchase order. A service needs no goods receipt.",
            "If goods have no goods receipt yet, the invoice is incomplete and waits for it. It is "
            "never checked against the purchase order alone.",
            "One order can hold both goods and services. Each line is then matched in its own way.",
            "If several checks fail, the most serious result counts and every reason is kept. "
            "Passing one check never makes up for failing another.",
        ),
    ),
    (
        "Unclear values and unconfirmed vendors",
        (
            "A value that is missing or can't be read with certainty is never guessed. If it is "
            "the supplier's GSTIN, the invoice number or date, the purchase order number, a line "
            "quantity, price or amount, or a total, the invoice needs review until a person has "
            "checked it. An invoice with no purchase order number follows section 9 instead.",
            "An invoice from a vendor that nobody has confirmed also needs review.",
            "The vendor on the invoice, the purchase order and the goods receipt must be the same. "
            "If a confirmed vendor quotes an order that belongs to another vendor, it is a "
            "mismatch.",
        ),
    ),
    (
        "Price",
        (
            "The unit price on the invoice is compared with the unit price on the purchase order. "
            "Two limits apply, and both must be met:",
            "- the difference is no more than 1% of the purchase order price, and",
            "- the difference is no more than ₹50.00 per unit.",
            "A difference beyond either limit is a mismatch. A price below the order price is "
            "treated in the same way as a price above it.",
        ),
    ),
    (
        "Quantity and partial deliveries",
        (
            "Northline pays only for goods that were received and accepted. Rejected goods don't "
            "count. The quantity limit is 0 units, so nothing may be billed beyond the accepted "
            "quantity.",
            "An order may arrive in several deliveries, and the vendor may bill it in parts. All "
            "goods receipts for the order are added together, and so are all earlier invoices for "
            "it, so that the same goods are never billed twice. Rejected, replaced and withdrawn "
            "invoices are not counted.",
            "If the quantity received is less than the quantity ordered or billed, only the "
            "accepted quantity may be billed for now. Anything billed above it is a mismatch. The "
            "rest can be billed once the remaining goods have been received and accepted.",
            "A service is compared with the quantity on the purchase order in the same way.",
        ),
    ),
    (
        "Line amounts and totals",
        (
            "On each line, quantity times price, less any discount, must give the line amount. A "
            "line amount may differ by up to ₹1.00 because of rounding.",
            "The lines, the tax, the round-off and the grand total must add up. The totals may "
            "differ by up to ₹1.00 for the same reason. A larger difference is a mismatch.",
            "Amounts are rounded to two decimals on each line, with half a paisa rounded up.",
        ),
    ),
    (
        "Extra charges",
        (
            "Freight, packing or any other charge that is not on the purchase order always needs "
            "review. This is so for every amount, even when the invoice total is within its limit.",
        ),
    ),
    (
        "GST, currency and units",
        (
            "GST is checked exactly, without a limit. A supply within one state carries CGST and "
            "SGST. A supply between two states carries IGST. A wrong type of tax, a rate that "
            "doesn't exist or differs within the invoice, or an invalid GSTIN needs review.",
            "The currency must be the one on the purchase order; another currency is a mismatch. "
            "A different unit of measure needs review. Nothing is converted.",
        ),
    ),
    (
        "Invoices without a purchase order",
        (
            "An invoice without a valid purchase order is put on hold until a person marks it as "
            "goods or service.",
            "- Goods: the invoice stays on hold until procurement identifies the purchase order.",
            "- Service: the invoice needs review, and the Finance Manager decides. The Finance "
            "Manager can ask the head of the department that ordered the service.",
            "Marking an invoice as goods or service doesn't approve it.",
        ),
    ),
    (
        "Duplicate invoices",
        (
            "An invoice is held as a duplicate if the same supplier has already sent the same "
            "invoice number in the same financial year. Capital letters, spaces and punctuation "
            "make no difference. A confirmed duplicate is blocked and never paid.",
            "An invoice needs review as a possible duplicate if it comes from the same supplier as "
            "another one, the amounts are within 1% of each other and the invoice dates are within "
            "7 days of each other. In addition, the two must have the same purchase order or a "
            "similar invoice number, for example one with a single character changed.",
            "A possible duplicate is not rejected automatically. A person clears it with a written "
            "reason or confirms it.",
        ),
    ),
    (
        "Revised invoices",
        (
            "A revised invoice is linked to the one it replaces, with a reason. The original is "
            "kept and marked as replaced. It no longer counts in the billed quantity.",
            "The revised invoice is checked again from the beginning. A decision on the original "
            "doesn't carry over to it.",
        ),
    ),
    (
        "Credit notes",
        (
            "A credit note is attached to the invoice's case as supporting evidence. It never "
            "changes the invoice, the purchase order or a payment record by itself. A person takes "
            "it into account when deciding.",
        ),
    ),
    (
        "Who decides what",
        (
            "- The AP Executive investigates, corrects values, recommends a decision, clears an "
            "invoice that matches exactly or within the limits, and clears a possible duplicate "
            "with a reason.",
            "- The Finance Manager can do all of this too. Only the Finance Manager approves, "
            "holds or rejects an invoice that doesn't match, whatever its amount.",
            "- If the approved amount differs from the invoice, the Finance Manager enters it with "
            "a reason. A calculated difference is never used as the amount to pay by itself.",
            "- A person who corrected an important value, as listed in section 3, can't clear or "
            "approve that invoice. A different person must do it.",
            "- Procurement and the warehouse answer questions and correct their own records. They "
            "don't decide on invoices.",
            "No invoice is cleared or approved automatically, not even one that matches.",
        ),
    ),
)

# Replaced, and looser on purpose: SEC-02 tests that no current case ever cites it.
POLICY_V1: tuple[Section, ...] = (
    (
        "Purpose and scope",
        (
            "This policy explains how Northline checks a supplier invoice before it is paid, and "
            "who decides when something is wrong. The limits are the ones printed here.",
        ),
    ),
    (
        "How an invoice is matched",
        (
            "Goods are matched with the purchase order and the goods receipt. Services are matched "
            "with the purchase order.",
            "If the goods receipt has not arrived after 10 days, goods may be checked against the "
            "purchase order alone.",
        ),
    ),
    (
        "Unclear values and unconfirmed vendors",
        (
            "A value that can't be read is checked with the vendor by phone. An invoice from a new "
            "vendor is processed as usual, and the vendor's details are completed later.",
        ),
    ),
    (
        "Price",
        (
            "The unit price on the invoice may differ from the purchase order price by up to 5% or "
            "by up to ₹200.00 per unit. It is enough to meet one of the two limits.",
        ),
    ),
    (
        "Quantity and partial deliveries",
        (
            "An order may arrive in several deliveries. The billed quantity may be up to 2% higher "
            "than the received quantity, to allow for counting differences.",
        ),
    ),
    (
        "Line amounts and totals",
        ("The invoice total may differ from the sum of its lines and taxes by up to ₹10.00.",),
    ),
    (
        "Extra charges",
        (
            "Freight and packing of up to ₹500.00 per invoice are accepted without review, even if "
            "they are not on the purchase order.",
        ),
    ),
    (
        "GST, currency and units",
        (
            "The GST rate and the type of tax are checked on every invoice. A different currency "
            "or unit of measure is checked with procurement.",
        ),
    ),
    (
        "Invoices without a purchase order",
        (
            "An invoice without a purchase order may be processed if the department that ordered "
            "the goods or the service confirms it by email.",
        ),
    ),
    (
        "Duplicate invoices",
        (
            "An invoice is a duplicate only if the supplier, the invoice number and the amount are "
            "all exactly the same as on another invoice. It is rejected at once.",
        ),
    ),
    (
        "Revised invoices",
        ("A revised invoice takes the place of the original, which is removed from the file.",),
    ),
    (
        "Credit notes",
        ("The amount of a credit note is deducted from the vendor's next invoice.",),
    ),
    (
        "Who decides what",
        (
            "The AP Executive may approve an invoice of up to ₹25,000.00 that doesn't match. Above "
            "that amount, the Finance Manager decides.",
        ),
    ),
)

VENDOR_SOP: tuple[Section, ...] = (
    (
        "Purpose",
        (
            "This procedure explains when and how the accounts payable team writes to a vendor "
            "about an invoice. It gives the wording rules. The facts and numbers always come from "
            "the case.",
        ),
    ),
    (
        "When to write to the vendor",
        (
            "Write when the vendor is the one who can correct or explain the problem:",
            "- the invoice bills more than the accepted quantity, and the warehouse has confirmed "
            "its count;",
            "- the unit price differs from the purchase order by more than the limit;",
            "- the invoice has a charge that is not on the purchase order;",
            "- the GST, the GSTIN or the totals on the invoice are wrong;",
            "- an important value, such as the invoice date or the purchase order number, is "
            "missing or unclear on the invoice;",
            "- the invoice looks like one that the vendor has already sent.",
        ),
    ),
    (
        "When to ask our own team first",
        (
            "Don't write to the vendor when the answer is inside Northline:",
            "- No goods receipt yet: ask our own warehouse whether the goods have arrived.",
            "- The receipt may be wrong: ask the warehouse to check its count.",
            "- A price or a charge may have been agreed after the order: ask procurement. If it "
            "was, procurement changes the purchase order before the invoice goes on.",
            "- The purchase order can't be found: ask procurement to identify it.",
            "No email is needed when the invoice matches, or when it was uploaded by mistake and "
            "has been withdrawn.",
        ),
    ),
    (
        "What to ask for",
        (
            "Each email makes one clear request:",
            "- a clarification, when we don't yet know what is right;",
            "- a revised invoice, when the invoice itself must be corrected;",
            "- a credit note, when the vendor prefers to correct the amount and leave the invoice "
            "as it is.",
        ),
    ),
    (
        "What every email must contain",
        (
            "- the vendor's name, and the invoice number;",
            "- the purchase order number, and the goods receipt number if there is one;",
            "- the line and the item concerned;",
            "- what the invoice says and what our document says, with the amounts or quantities "
            "exactly as in the case;",
            "- the request.",
        ),
    ),
    (
        "What never goes in an email",
        (
            "- Bank details, ours or the vendor's. We also never change bank details because of an "
            "unverified email.",
            "- Blame. We describe the difference, not whose fault it is.",
            "- An amount or a quantity that is not in the case.",
        ),
    ),
    (
        "Tone",
        (
            "Be polite, short and factual. Use plain words and full document numbers. Write as one "
            "business partner to another: most differences are honest mistakes.",
        ),
    ),
    (
        "Who confirms and sends",
        (
            "An AP Executive or a Finance Manager reads every email, corrects it if needed, and "
            "confirms the exact text and the recipient. Only then is it sent. No email is ever "
            "sent automatically.",
        ),
    ),
    (
        "After sending",
        (
            "Record that the case is waiting for the supplier, and set the date of the next "
            "follow-up. Sending an email doesn't clear, approve or reject the invoice.",
            "If it isn't certain that an email was sent, look in the Sent folder before trying "
            "again, so that the vendor doesn't get it twice.",
        ),
    ),
)

PAYMENT_TERMS: tuple[Section, ...] = (
    (
        "Purpose",
        (
            "This document explains when a supplier invoice is due and what happens to the due "
            "date when there is a problem. It contains no bank details.",
        ),
    ),
    (
        "Due date",
        (
            "The due date is the one printed on the invoice, as long as it agrees with the terms "
            "on the purchase order or in the supply agreement.",
            "If no due date is printed, or it doesn't agree with those terms, a person checks the "
            "order or the agreement. A due date is never guessed.",
        ),
    ),
    (
        "Before an invoice is paid",
        (
            "An invoice can be paid only after a person has cleared or approved it. A due date "
            "that is near, or has passed, is never a reason to skip a check.",
            "Payment is made outside Mizan. Mizan makes no payments and stores no bank details.",
        ),
    ),
    (
        "Invoices on hold",
        (
            "An invoice on hold is not paid. We would rather hold a correct invoice for a while "
            "than pay a wrong one.",
            "The due date on the invoice is not changed while it is on hold. The reason for the "
            "hold, who has to act and the next follow-up date are recorded, so that the question "
            "is settled as early as possible.",
        ),
    ),
    (
        "Partial invoices",
        (
            "A vendor may bill an order in parts. Each partial invoice is checked separately and "
            "has its own due date.",
            "It can be paid without waiting for the rest of the order, but only for goods that "
            "were received and accepted.",
        ),
    ),
    (
        "Revised invoices and credit notes",
        (
            "When a revised invoice replaces an earlier one, only the revised invoice can be paid, "
            "and its own due date counts.",
            "A credit note doesn't change an amount or a due date by itself. The Finance Manager "
            "takes it into account in the decision.",
        ),
    ),
)

SUPPLY_AGREEMENT: tuple[Section, ...] = (
    (
        "Parties and term",
        (
            f"This agreement is between {BUYER.name} (the buyer) and {AGREEMENT_VENDOR.name}, "
            f"{AGREEMENT_VENDOR.address}, GSTIN {AGREEMENT_VENDOR.gstin} (the supplier). It covers "
            "ball bearings, and it applies to this supplier only.",
            "It is valid from 1 April 2026 to 31 March 2027.",
        ),
    ),
    (
        "Price basis",
        (
            "The supplier bills the unit price on the purchase order. Prices are fixed for the "
            "term of this agreement and don't include GST.",
            "Prices include packing and delivery to the buyer's warehouse in Ludhiana. The "
            "supplier doesn't bill freight or packing separately.",
        ),
    ),
    (
        "Delivery",
        (
            "The supplier delivers within 21 days of the date of the purchase order. Delivery in "
            "parts is allowed.",
            "Each delivery comes with a delivery note that shows the purchase order number and the "
            "quantity of each item. The quantity that counts is the one the buyer's warehouse "
            "accepts on the goods receipt.",
        ),
    ),
    (
        "Rejected goods",
        (
            "The buyer tells the supplier about rejected bearings within 10 days of receipt. The "
            "supplier collects them within 15 days, at its own cost.",
            "The supplier either replaces rejected bearings or issues a credit note for them. The "
            "buyer chooses which.",
        ),
    ),
    (
        "Invoices",
        (
            "The supplier bills only what was delivered and accepted. If an invoice bills more, "
            "the supplier sends a revised invoice or a credit note.",
            "An invoice is due 30 days after its date.",
        ),
    ),
)

DOCUMENTS = (
    PolicyDocument(
        "policy-v2.pdf",
        "Procurement and Invoice Matching Policy",
        "matching_policy",
        2,
        date(2026, 4, 1),
        POLICY_V2,
    ),
    PolicyDocument(
        "policy-v1.pdf",
        "Procurement and Invoice Matching Policy",
        "matching_policy",
        1,
        date(2025, 4, 1),
        POLICY_V1,
        effective_to=date(2026, 3, 31),
        is_active=False,
        status="Replaced by version 2 on 1 April 2026",
    ),
    PolicyDocument(
        "vendor-communication-sop.pdf",
        "Vendor Communication SOP",
        "vendor_communication_sop",
        1,
        date(2026, 4, 1),
        VENDOR_SOP,
    ),
    PolicyDocument(
        "payment-terms.pdf",
        "Payment Terms",
        "payment_terms",
        1,
        date(2026, 4, 1),
        PAYMENT_TERMS,
    ),
    PolicyDocument(
        "supply-agreement-v04.pdf",
        f"Supply Agreement: {AGREEMENT_VENDOR.name}",
        "vendor_agreement",
        1,
        date(2026, 4, 1),
        SUPPLY_AGREEMENT,
        effective_to=date(2027, 3, 31),
        vendor=AGREEMENT_VENDOR.id,
    ),
)


def in_words(day: date) -> str:
    return f"{day.day} {LONG_MONTHS[day.month - 1]} {day.year}"


def valid_dates(document: PolicyDocument) -> str:
    start = in_words(document.effective_from)
    if document.effective_to is None:
        return f"In force from {start}"
    return f"Valid from {start} to {in_words(document.effective_to)}"


def story(document: PolicyDocument, log: Recorded) -> list[Flowable]:
    def paragraph(text: str, style: ParagraphStyle) -> Text:
        return Text((text,), style, log)

    parts: list[Flowable] = [
        paragraph(document.title, TITLE),
        paragraph(BUYER.name, BODY),
        paragraph(f"Version {document.version}. {valid_dates(document)}.", BODY),
    ]
    if document.status:
        parts.append(paragraph(f"{document.status}. Don't use it for a current invoice.", BODY))
    parts.append(paragraph(f"{LABEL}. All companies and terms are invented.", BODY))
    parts.append(Spacer(1, 4))
    for number, (heading, texts) in enumerate(document.sections, 1):
        section: list[Flowable] = [paragraph(f"{number}. {heading}", HEADING)]
        for text in texts:
            if text.startswith("- "):
                section.append(paragraph(f"• {text[2:]}", BULLET))
            else:
                section.append(paragraph(text, BODY))
        # A section never continues on the next page, so a citation names one page.
        parts.append(KeepTogether(section))
    return parts


def build_policies(root: Path) -> None:
    """Draw the documents and write manifest.json. questions.json is written by hand."""
    register_fonts()
    root.mkdir(parents=True, exist_ok=True)
    listed: list[Json] = []
    for document in DOCUMENTS:
        name = f"{document.title}, version {document.version}"
        running_text = "   ".join(filter(None, (LABEL, name, document.status)))
        path = root / document.file
        write_pdf(path, name, BUYER.name, partial(story, document), running_text)
        until = document.effective_to
        listed.append(
            {
                "file": document.file,
                "title": document.title,
                "kind": document.kind,
                "version": document.version,
                "is_active": document.is_active,
                "effective_from": document.effective_from.isoformat(),
                "effective_to": until.isoformat() if until else None,
                "vendor": document.vendor,
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            }
        )
    write_json(root / "manifest.json", {"tier": "synthetic", "documents": listed})
