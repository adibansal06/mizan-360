"""Which vendor a document belongs to (ARCHITECTURE F4, RECONCILIATION_POLICY sections 3 and 6).

A GSTIN links a document by itself. A name only suggests. Characters 3 to 12 of a GSTIN are the
company's PAN, so two GSTINs with one PAN are one company, and with two PANs never are.

Locks, always in this order: the client's vendors (`lock`), then the order (`runs.lock_order_of`).
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal
from uuid import UUID, uuid4

from sqlalchemy import func, or_, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from mizan import audit, jobs, records
from mizan.models import (
    Document,
    ExtractedField,
    GoodsReceipt,
    Invoice,
    PurchaseOrder,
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
    """Until the transaction ends, nobody else adds, confirms or links a vendor of this client."""
    key = f"vendors:{org_id}"
    db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": key})


# ---- What a document says ----


@dataclass(frozen=True)
class Printed:
    name: str | None
    gstin: str | None  # as printed, also if it isn't valid
    usable_gstin: str | None  # only a valid one that was found on the page


def printed_on(db: Session, document: Document) -> Printed | None:
    """Null: it wasn't read yet, or its type is in question."""
    record = records.record_of(db, document)
    if record is None:
        return None
    fields = {
        field.name: field
        for field in db.scalars(
            select(ExtractedField).where(
                ExtractedField.run_id == record.run_id,
                ExtractedField.name.in_(("vendor_name", "vendor_gstin", "buyer_gstin")),
            )
        )
    }
    ours, buyer = fields["vendor_gstin"], fields.get("buyer_gstin")
    usable = ours.value if ours.confidence == "verified" else None
    if buyer and usable == buyer.value:  # one of the two was misread: never add ourselves
        usable = None
    return Printed(fields["vendor_name"].value, ours.value or ours.raw_text, usable)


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


Because = Literal["same_pan", "similar_name"]


def suggestions(db: Session, printed: Printed) -> list[tuple[Vendor, Because]]:
    """For a document without a vendor. Worked out each time, so it is never out of date."""
    if printed.usable_gstin:
        company = by_identifier(db, "pan", pan_of(printed.usable_gstin))
        return [(company, "same_pan")] if company else []
    if not printed.name:
        return []
    alike = func.max(func.similarity(VendorAlias.name_key, name_key(printed.name)))
    found = db.scalars(
        select(Vendor)
        .join(VendorAlias, VendorAlias.vendor_id == Vendor.id)
        .where(Vendor.status == "confirmed")
        .group_by(Vendor.id)
        .having(alike >= SIMILAR_NAMES_FROM)
        .order_by(alike.desc(), Vendor.id)
        .limit(MAX_SUGGESTIONS)
    )
    return [(vendor, "similar_name") for vendor in found]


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
    """Links the document, or adds an unverified vendor for a GSTIN of an unknown company.
    A known company's new GSTIN stays a suggestion."""
    printed = printed_on(db, document)
    if document.vendor_id or printed is None or (gstin := printed.usable_gstin) is None:
        return
    vendor = by_identifier(db, "gstin", gstin)
    if vendor is None:
        if by_identifier(db, "pan", pan_of(gstin)):
            return
        vendor = Vendor(name=printed.name)
        db.add(vendor)
        db.flush()
        add_identifier(db, vendor, "gstin", gstin)
        add_identifier(db, vendor, "pan", pan_of(gstin))
        audit.record(
            db, "vendor.created", entity_type="vendor", entity_id=vendor.id,
            org_id=document.org_id, after={"document_id": str(document.id)},
        )  # fmt: skip
    elif vendor.name is None and vendor.status == "unverified":
        vendor.name = printed.name
    if printed.name:
        db.execute(
            insert(VendorAlias)
            .values(vendor_id=vendor.id, name=printed.name, name_key=name_key(printed.name))
            .on_conflict_do_nothing(index_elements=["org_id", "vendor_id", "name_key"])
        )
    set_vendor(document, vendor)
    audit.record(
        db, "document.vendor_linked", entity_type="document", entity_id=document.id,
        org_id=document.org_id, after={"vendor_id": str(vendor.id), "via": "gstin"},
    )  # fmt: skip
    db.flush()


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


def check_again(db: Session, document: Document, vendor: Vendor, gstins: Sequence[str]) -> None:
    """Every document of this vendor, and every one waiting with these GSTINs. Each job checks all
    undecided invoices of its document's order. Every call uses new keys, because `enqueue`
    ignores a key it has seen."""
    waiting = [
        select(table.document_id).where(table.vendor_gstin.in_(gstins))
        for table in (Invoice, PurchaseOrder, GoodsReceipt)
    ]
    others = db.scalars(
        select(Document.id).where(
            or_(
                Document.vendor_id == vendor.id,
                Document.vendor_id.is_(None) & or_(*(Document.id.in_(ids) for ids in waiting)),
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
