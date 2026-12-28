"""Which vendor a document belongs to (ARCHITECTURE F4, RECONCILIATION_POLICY sections 3 and 6).

A GSTIN links a document by itself. A name only suggests. Characters 3 to 12 of a GSTIN are the
company's PAN, so two GSTINs with one PAN are one company, and with two PANs never are.

Locks, always in this order: the client's vendors (`lock`), then the order (`runs.lock_order_of`).
"""

import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import Literal
from uuid import UUID, uuid4

from sqlalchemy import ColumnElement, func, or_, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from mizan import audit, jobs, records
from mizan.models import (
    Document,
    GoodsReceipt,
    Invoice,
    PurchaseOrder,
    User,
    Vendor,
    VendorAlias,
    VendorIdentifier,
)

# How alike two names must be to suggest a vendor: 0 (nothing) to 1 (the same), by pg_trgm.
# In D01 to D20 no two different vendors reach it (tests/test_vendors.py). It only suggests.
SIMILAR_NAMES_FROM = 0.5
MAX_SUGGESTIONS = 3

_LEGAL_ENDINGS = {"pvt", "private", "ltd", "limited", "llp"}


def name_key(name: str) -> str:
    """The name to compare: without case, punctuation, "M/s" and endings such as "Pvt. Ltd."."""
    words = re.sub(r"[\W_]+", " ", name.replace("&", " and ").casefold()).split()
    if words[:2] == ["m", "s"]:
        words = words[2:]
    kept = list(words)
    while kept and kept[-1] in _LEGAL_ENDINGS:
        kept.pop()
        if kept[-1:] == ["p"]:  # (P) Ltd.
            kept.pop()
    return " ".join(kept or words)


def pan_of(gstin: str) -> str:
    return gstin[2:12]


def lock(db: Session, org_id: UUID) -> None:
    """Until the transaction ends, nobody else adds, confirms or links a vendor of this client, and
    no other check of its invoices runs (runs.check_invoices)."""
    key = f"vendors:{org_id}"
    db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": key})


# ---- What a document says ----


@dataclass(frozen=True)
class Printed:
    name: str | None
    gstin: str | None  # as printed, also if it isn't valid
    sure_gstin: str | None  # a valid one that was found on the page, or that a person gave
    usable_gstin: str | None  # the same, unless it is the buyer's own
    gstin_on_page: bool  # False: nobody else can see the usable one there
    name_on_page: bool

    @property
    def gstin_to_add(self) -> str | None:
        """One that nobody can see on the page may find a vendor, but is never added to one."""
        return self.usable_gstin if self.gstin_on_page else None

    @property
    def name_to_add(self) -> str | None:
        return self.name if self.name_on_page else None


def printed_on(db: Session, document: Document) -> Printed | None:
    """Null: it wasn't read yet, or its type is in question."""
    record = records.record_of(db, document)
    if record is None:
        return None
    fields = records.values_of(db, record.run_id).header
    ours, buyer, name = fields["vendor_gstin"], fields.get("buyer_gstin"), fields["vendor_name"]
    sure = ours.value if ours.is_sure else None
    # The same as the buyer's: one of the two was misread. Never add ourselves.
    usable = None if buyer and sure == buyer.value else sure
    return Printed(
        name=name.value,
        gstin=ours.value or ours.raw_text,
        sure_gstin=sure,
        usable_gstin=usable,
        gstin_on_page=usable is not None and ours.is_seen,
        name_on_page=name.value is not None and name.is_seen,
    )


# ---- Finding a vendor ----


def by_identifier(db: Session, kind: Literal["gstin", "pan"], value: str) -> Vendor | None:
    return db.scalar(
        select(Vendor)
        .join(VendorIdentifier, VendorIdentifier.vendor_id == Vendor.id)
        .where(VendorIdentifier.kind == kind, VendorIdentifier.value == value)
        .execution_options(populate_existing=True)
    )


def identifiers_of(db: Session, vendor: Vendor, kind: Literal["gstin", "pan"]) -> list[str]:
    return list(
        db.scalars(
            select(VendorIdentifier.value)
            .where(VendorIdentifier.vendor_id == vendor.id, VendorIdentifier.kind == kind)
            .order_by(VendorIdentifier.value)
        )
    )


def is_unused(db: Session, vendor: Vendor) -> bool:
    """Nobody confirmed it, and no document is linked to it any more: its GSTIN may have been a
    misreading. It can't be deleted, so it is offered nowhere until a document takes it over."""
    return (
        vendor.status == "unverified"
        and db.scalar(select(Document.id).where(Document.vendor_id == vendor.id).limit(1)) is None
    )


def company_of(db: Session, gstin: str) -> Vendor | None:
    """The vendor with this PAN, unless it is unused."""
    vendor = by_identifier(db, "pan", pan_of(gstin))
    return None if vendor is None or is_unused(db, vendor) else vendor


def on_no_document(db: Session, gstins: Sequence[str]) -> list[str]:
    """Those that no document shows as its supplier's GSTIN now."""
    return [gstin for gstin in gstins if not any(_with_gstin(db, gstin, on_page=True))]


def _with_gstin(db: Session, gstin: str, on_page: bool) -> Iterator[Document]:
    """The documents that name this supplier, with a GSTIN that can or can't be seen on them."""
    for document in db.scalars(select(Document).where(_names_gstin([gstin]))):
        printed = printed_on(db, document)
        if printed and printed.usable_gstin == gstin and printed.gstin_on_page == on_page:
            yield document


def _names_gstin(gstins: Sequence[str]) -> ColumnElement[bool]:
    return or_(
        *(
            Document.id.in_(select(table.document_id).where(table.vendor_gstin.in_(gstins)))
            for table in (Invoice, PurchaseOrder, GoodsReceipt)
        )
    )


Because = Literal["same_pan", "similar_name"]


def suggestions(db: Session, printed: Printed) -> list[tuple[Vendor, Because]]:
    """For a document without a vendor. Worked out each time, so it is never out of date."""
    if printed.usable_gstin:
        company = company_of(db, printed.usable_gstin)
        return [(company, "same_pan")] if company else []
    return [(vendor, "similar_name") for vendor in similar_names(db, printed.name)]


def similar_names(db: Session, name: str | None, other_than: UUID | None = None) -> list[Vendor]:
    """Confirmed vendors with a name like this one, the most alike first."""
    if not name:
        return []
    alike = func.max(func.similarity(VendorAlias.name_key, name_key(name)))
    found = db.scalars(
        select(Vendor)
        .join(VendorAlias, VendorAlias.vendor_id == Vendor.id)
        .where(Vendor.status == "confirmed", Vendor.id.is_distinct_from(other_than))
        .group_by(Vendor.id)
        .having(alike >= SIMILAR_NAMES_FROM)
        .order_by(alike.desc(), Vendor.id)
        .limit(MAX_SUGGESTIONS)
    )
    return list(found)


def search(db: Session, q: str, limit: int) -> Sequence[Vendor]:
    """Confirmed vendors, by part of a name or of a GSTIN."""
    found = select(Vendor).where(Vendor.status == "confirmed")
    if q:
        known_as = select(VendorAlias.vendor_id).where(
            VendorAlias.name.icontains(q, autoescape=True)
        )
        with_id = select(VendorIdentifier.vendor_id).where(
            VendorIdentifier.value.icontains(q, autoescape=True)
        )
        found = found.where(
            or_(
                Vendor.name.icontains(q, autoescape=True),
                Vendor.id.in_(known_as),
                Vendor.id.in_(with_id),
            )
        )
    return db.scalars(found.order_by(func.lower(Vendor.name), Vendor.id).limit(limit)).all()


# ---- Linking. The caller holds both locks. ----


def link_by_gstin(db: Session, document: Document) -> None:
    """Links the document, or adds an unverified vendor for a GSTIN of an unknown company. A known
    company's new GSTIN stays a suggestion. A GSTIN that nobody can see on the page only finds a
    vendor that is in use."""
    printed = printed_on(db, document)
    if document.vendor_id or printed is None or (gstin := printed.usable_gstin) is None:
        return
    vendor = by_identifier(db, "gstin", gstin)
    company = vendor or by_identifier(db, "pan", pan_of(gstin))
    if company is None or is_unused(db, company):
        if printed.gstin_to_add is None:
            return
        vendor = _start(db, document, company, printed.name_to_add, gstin)
    elif vendor is None:
        return
    elif vendor.name is None and vendor.status == "unverified":
        vendor.name = printed.name_to_add
    if printed.gstin_on_page:
        _add_alias(db, vendor, printed)
    set_vendor(document, vendor)
    audit.record(
        db, "document.vendor_linked", entity_type="document", entity_id=document.id,
        org_id=document.org_id, after={"vendor_id": str(vendor.id), "via": "gstin"},
    )  # fmt: skip
    db.flush()


def _start(
    db: Session, document: Document, unused: Vendor | None, name: str | None, gstin: str
) -> Vendor:
    """A new vendor, or an unused one of the same company taken over by this document."""
    vendor = unused or Vendor()
    vendor.name = name  # the unused one's may come from the same misreading as its GSTIN
    db.add(vendor)
    db.flush()
    if unused is None:
        add_identifier(db, vendor, "pan", pan_of(gstin))
    if by_identifier(db, "gstin", gstin) is None:
        add_identifier(db, vendor, "gstin", gstin)
    audit.record(
        db, "vendor.taken_over" if unused else "vendor.created", entity_type="vendor",
        entity_id=vendor.id, org_id=document.org_id, after={"document_id": str(document.id)},
    )  # fmt: skip
    # Where a person typed this GSTIN, it found nothing until now.
    waiting = {d.id for d in _with_gstin(db, gstin, on_page=False) if d.vendor_id is None}
    check_documents(db, document.org_id, waiting)
    return vendor


def _add_alias(db: Session, vendor: Vendor, printed: Printed) -> None:
    if name := printed.name_to_add:
        db.execute(
            insert(VendorAlias)
            .values(vendor_id=vendor.id, name=name, name_key=name_key(name))
            .on_conflict_do_nothing(index_elements=["org_id", "vendor_id", "name_key"])
        )


def after_correction(db: Session, document: Document, corrected: set[str], user: User) -> set[UUID]:
    """A person corrected or confirmed these header fields, so look up the vendor again. Gives the
    other documents that must be checked again because of it."""
    db.flush()
    printed = printed_on(db, document)
    if printed is None or not corrected & {"vendor_gstin", "buyer_gstin", "vendor_name"}:
        return set()
    old = db.get(Vendor, document.vendor_id, populate_existing=True) if document.vendor_id else None
    if corrected & {"vendor_gstin", "buyer_gstin"}:
        if old and (why := _why_not(db, document, old, printed, "vendor_gstin" in corrected)):
            document.vendor_id = document.vendor_linked_via = document.vendor_linked_by = None
            document.vendor_linked_at = document.vendor_link_reason = None
            audit.record(
                db, "document.vendor_unlinked", entity_type="document", entity_id=document.id,
                org_id=document.org_id, actor=user, before={"vendor_id": str(old.id)},
                after={"why": why},
            )  # fmt: skip
            db.flush()
        link_by_gstin(db, document)
    if old is None:
        return set()
    is_same = document.vendor_id == old.id and document.vendor_linked_via == "gstin"
    if is_same and printed.gstin_on_page:
        _add_alias(db, old, printed)
    if old.status == "confirmed":
        return set()
    if not is_unused(db, old):
        old.name = _first_name(db, old)  # it may have come from this document
        return set()
    # Those that waited for a person to add their GSTIN to it can take it over now.
    pans = identifiers_of(db, old, "pan")
    same_company = or_(
        *(
            Document.id.in_(
                select(table.document_id).where(func.substr(table.vendor_gstin, 3, 10).in_(pans))
            )
            for table in (Invoice, PurchaseOrder, GoodsReceipt)
        )
    )
    return set(db.scalars(select(Document.id).where(Document.vendor_id.is_(None), same_company)))


def _why_not(
    db: Session, document: Document, vendor: Vendor, printed: Printed, is_corrected: bool
) -> str | None:
    """Why the document can't stay linked to this vendor."""
    if document.vendor_linked_via == "gstin":
        known = identifiers_of(db, vendor, "gstin")
        return None if printed.usable_gstin in known else "gstin_corrected"
    gstin = printed.sure_gstin if is_corrected else printed.usable_gstin
    if gstin is None or pan_of(gstin) in identifiers_of(db, vendor, "pan"):
        return None  # a person's link needs no GSTIN, but it can't contradict one
    return "different_company"


def _first_name(db: Session, vendor: Vendor) -> str | None:
    """As first printed on a document that is linked to it now."""
    for document in db.scalars(
        select(Document)
        .where(Document.vendor_id == vendor.id)
        .order_by(Document.created_at, Document.id)
    ):
        printed = printed_on(db, document)
        if printed and printed.name_to_add:
            return printed.name_to_add
    return None


def add_identifier(db: Session, vendor: Vendor, kind: str, value: str) -> None:
    db.add(VendorIdentifier(vendor_id=vendor.id, kind=kind, value=value))


def set_vendor(
    document: Document, vendor: Vendor, person: UUID | None = None, reason: str | None = None
) -> None:
    document.vendor_id = vendor.id
    document.vendor_linked_via = "person" if person else "gstin"
    document.vendor_linked_by = person
    document.vendor_linked_at = func.now()
    document.vendor_link_reason = reason
    records.new_version(document)


def check_again(db: Session, document: Document, vendor: Vendor, gstins: Sequence[str]) -> None:
    """Every document of this vendor, and every one waiting with these GSTINs. Each job checks all
    undecided invoices of its document's order. Every call uses new keys, because `enqueue`
    ignores a key it has seen."""
    others = db.scalars(
        select(Document.id).where(
            or_(
                Document.vendor_id == vendor.id,
                Document.vendor_id.is_(None) & _names_gstin(gstins),
            )
        )
    )
    check_documents(db, document.org_id, {document.id, *others})


def check_documents(db: Session, org_id: UUID, documents: set[UUID]) -> None:
    action = uuid4()
    for document_id in sorted(documents):
        jobs.enqueue(
            db, "reconcile", {"document_id": str(document_id)}, org_id=org_id,
            key=f"{records.check_prefix(document_id)}{action}",
        )  # fmt: skip
