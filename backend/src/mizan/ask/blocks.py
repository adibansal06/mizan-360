"""What a tool gives: values with a key and their own words, both made by code.

The AI writes keys, such as {I1.total}, and code fills in the words (check.py). So a number can't
be mistyped, and can't get another number's label. The words for steps and problems are those of the
screens, and tests/test_words.py compares them with the frontend's words.ts.
"""

import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import fields
from datetime import date
from enum import StrEnum
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from mizan.ask.help import Topic
from mizan.investigation.evidence import masked
from mizan.listing import Filters, Sort
from mizan.logging import mask_text
from mizan.metrics import Acts, Step, StoppedBy

# ---- The words of the screens ----

ACTS: Mapping[Acts, str] = {
    Acts.AP_EXECUTIVE: "AP Executive",
    Acts.FINANCE_MANAGER: "Finance Manager",
    Acts.SUPPLIER: "Supplier",
    Acts.NOBODY: "No action needed",
}

# The label, after "1 invoice", and after "9 invoices".
STEP: Mapping[Step, tuple[str, str, str]] = {
    Step.CHECK_VALUES: ("Values to check", "has a value to check", "have a value to check"),
    Step.CLEAR: ("Ready to clear", "is ready to clear", "are ready to clear"),
    Step.MISSING_DOCUMENT: (
        "Order or receipt missing", "has no order or receipt yet", "have no order or receipt yet"),
    Step.UNREAD: ("Couldn't be read", "couldn't be read", "couldn't be read"),
    Step.DECIDE: ("Needs a decision", "needs a decision", "need a decision"),
    Step.CONFIRM_VENDOR: (
        "Vendor to confirm", "is from a vendor to confirm", "are from a vendor to confirm"),
    Step.ON_HOLD: ("On hold", "is on hold", "are on hold"),
    Step.SUPPLIER: ("Waiting for an answer", "waits for the supplier", "wait for the supplier"),
    Step.READING: ("Being read", "is being read", "are being read"),
    Step.DECIDED: ("Decided", "is decided", "are decided"),
}  # fmt: skip

NEXT: Mapping[Step, str] = {
    Step.CHECK_VALUES: "An AP Executive must check it on the document.",
    Step.CLEAR: "An AP Executive can clear it.",
    Step.MISSING_DOCUMENT: "An AP Executive must find the missing order or receipt.",
    Step.UNREAD: "An AP Executive must try it again, or upload a better copy.",
    Step.DECIDE: "Needs a Finance Manager's decision.",
    Step.CONFIRM_VENDOR: "A Finance Manager must confirm the vendor.",
    Step.ON_HOLD: "It is on hold until a Finance Manager decides.",
    Step.SUPPLIER: "Waits for the supplier's answer.",
    Step.READING: "Nobody has to do anything yet.",
    Step.DECIDED: "Nobody has to do anything any more.",
}

STOPS: Mapping[StoppedBy, str] = {
    StoppedBy.VALUE: "A value must be checked",
    StoppedBy.BILLED_ABOVE_ACCEPTED: "Billed more than accepted",
    StoppedBy.BILLED_ABOVE_ORDERED: "Billed more than ordered",
    StoppedBy.PRICE: "Price differs from the order",
    StoppedBy.NO_RECEIPT: "No goods receipt yet",
    StoppedBy.NO_ORDER: "No order found",
    StoppedBy.NEW_VENDOR: "New vendor, not confirmed",
    StoppedBy.GST_RATE: "GST rate differs from the order",
    StoppedBy.GST: "GST must be checked",
    StoppedBy.DUPLICATE: "Possible duplicate",
    StoppedBy.SUMS: "The sums don't add up",
    StoppedBy.EXTRA_CHARGE: "A charge that isn't on the order",
    StoppedBy.LINE: "A line doesn't fit the order",
    StoppedBy.DOCUMENT_TYPE: "Which type of document is it?",
    StoppedBy.OTHER: "Other",
}


def counted(n: int, one: str = "invoice", many: str = "invoices") -> str:
    """ "no invoices", "1 invoice", "9 invoices" """
    return f"no {many}" if n == 0 else f"1 {one}" if n == 1 else f"{n} {many}"


def in_words(day: date) -> str:
    return f"{day.day} {day:%B} {day.year}"


# ---- One value, and one thing that has values ----


class _Shape(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Place(_Shape):
    words: str
    compares: bool = False  # code has compared: "the most", "2 more", or a rule's sentence
    is_name: bool = False  # a name or a number: never written with another first letter


Kind = Literal["search", "analysis", "invoice", "policy", "vendor", "help", "card"]
LETTER: Mapping[Kind, str] = {
    "search": "Q", "analysis": "A", "invoice": "I", "policy": "P", "vendor": "V", "help": "H",
    "card": "C",
}  # fmt: skip


class ListFilters(_Shape):
    """The query of GET /documents that gives exactly the invoices of a result."""

    q: str | None = None
    vendor_id: str | None = None
    acts: Acts | None = None
    step: Step | None = None
    problem: list[StoppedBy] | None = None
    order_number: str | None = None
    uploaded_from: date | None = None
    uploaded_to: date | None = None
    dated_from: date | None = None
    dated_to: date | None = None
    sort: Sort | None = None


_SAME_NAME = {field.name for field in fields(Filters)} & set(ListFilters.model_fields)


def list_filters(filters: Filters, sort: Sort | None = None) -> ListFilters:
    """Raises ValueError for a filter that the list doesn't have."""
    if filters.stopped or filters.status or filters.outcome or filters.sheet:
        raise ValueError("no link for these filters")
    same = {name: getattr(filters, name) or None for name in _SAME_NAME - {"vendor_id"}}
    return ListFilters(
        **same, problem=list(filters.problems) or None, sort=sort,
        vendor_id=str(filters.vendor_id) if filters.vendor_id else None,
    )  # fmt: skip


class Block(_Shape):
    """`places`: the key after the id, such as "L1.billed". "" is the id itself."""

    id: str
    kind: Kind
    places: dict[str, Place]
    notes: list[str] = []  # our own remarks, for the AI
    text: str | None = None  # a policy section, word for word
    # What a click on the source opens. One of these, by kind.
    opens: ListFilters | None = None
    document_id: UUID | None = None  # an invoice, or a policy document
    heading: str | None = None
    vendor_id: UUID | None = None
    is_opened: bool = False  # an invoice with everything about it, and not only its row


_SHORT = re.compile(r"\b(?:ltd|pvt|co|inc)\.$", re.IGNORECASE)


def place(words: str, *, compares: bool = False, keep: Collection[str] = ()) -> Place:
    """Masked, on one line, and without the full stop that would end a sentence too early. `keep`:
    numbers of documents, which can look like a phone number."""
    shown = " ".join(masked(words, keep).split())
    without = shown.rstrip(". ") or shown
    return Place(words=f"{without}." if _SHORT.search(f"{without}.") and shown[-1] == "."
                 else without, compares=compares)  # fmt: skip


def name(words: str) -> Place:
    return Place(words=" ".join(mask_text(words).split()), is_name=True)


def number(words: str) -> Place:
    return Place(words=" ".join(masked(words, [words]).split()), is_name=True)


# ---- For the screen ----


class Bar(_Shape):
    label: str
    words: str
    size: float  # 0 to 1, of the longest bar. Only how long it is drawn
    few: bool  # fewer than 5 invoices
    opens: ListFilters | None  # null: no list shows exactly these


class Analysis(_Shape):
    title: str
    words: str  # over all invoices
    change: str | None
    bars: Sequence[Bar]
    notes: Sequence[str]
    opens: ListFilters | None


class VendorRow(_Shape):
    id: UUID
    name: str | None
    is_confirmed: bool
    invoices: int
    stopped: int
    has_address: bool


class VendorsFound(_Shape):
    total: int
    rows: Sequence[VendorRow]


class ActionKind(StrEnum):
    EMAIL = "email"
    EXPLAIN = "explain"


class Action(_Shape):
    kind: ActionKind
    document_id: UUID
    run_id: UUID


class Result(_Shape):
    """Of one tool. `said` and `found` are for the person, in our own words."""

    said: str
    found: str
    blocks: Sequence[Block] = ()
    note: str | None = None  # to the AI, when there is no block: nothing found, or not possible
    analysis: Analysis | None = None
    vendors: VendorsFound | None = None
    topic: Topic | None = None  # of the help that was asked for
    action: Action | None = None
    keyword_only: bool = False  # the policies were searched by words only


def id_number(id: str) -> int:
    return int(id[1:])


def everything(results: Sequence[Result]) -> dict[str, Place]:
    """Every place that can be used in the answer: "I1.total"."""
    return {
        f"{block.id}.{key}" if key else block.id: value
        for result in results
        for block in result.blocks
        for key, value in block.places.items()
    }


def dump(result: Result) -> dict[str, Any]:
    return result.model_dump(mode="json", exclude_defaults=True)
