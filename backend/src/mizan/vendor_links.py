"""The vendor of a document over the API: see it, link it, confirm it (policy, section 6)."""

from datetime import datetime
from enum import StrEnum
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session

from mizan import audit, vendors
from mizan.auth import CurrentUser, Principal, require
from mizan.db import Db
from mizan.documents import UPLOAD_PATH, Corrector, can_read, find_document
from mizan.errors import ApiError, error_responses
from mizan.extraction.parse import pan_of
from mizan.models import Document, User, Vendor
from mizan.policy import Permission, Role, is_allowed
from mizan.reconciliation import runs
from mizan.vendors import Printed

router = APIRouter(tags=["vendors"])


class VendorStatus(StrEnum):
    UNVERIFIED = "unverified"
    CONFIRMED = "confirmed"


class VendorOut(BaseModel):
    id: UUID
    name: str | None = Field(description="Null if no document printed a readable name.")
    status: VendorStatus
    gstins: list[str]
    pan: str | None
    confirmed_by: str | None
    confirmed_at: datetime | None


class VendorList(BaseModel):
    items: list[VendorOut]


class LinkStatus(StrEnum):
    CONFIRMED = "confirmed"
    NOT_CONFIRMED = "not_confirmed"
    SUGGESTED = "suggested"
    NONE = "none"


class LinkedVia(StrEnum):
    GSTIN = "gstin"
    PERSON = "person"


class Because(StrEnum):
    SAME_PAN = "same_pan"
    SIMILAR_NAME = "similar_name"


class SuggestionOut(BaseModel):
    vendor: VendorOut
    because: Because = Field(
        description="`same_pan`: the same company with a new GST registration. `similar_name`: only"
        " a hint."
    )


class Accepted(BaseModel):
    """Everything that a confirmation accepts, and nothing else is saved."""

    model_config = ConfigDict(extra="forbid")

    vendor_id: UUID
    name: str | None
    gstins: list[str]
    gstins_on_no_document: list[str] = Field(
        description="Those of `gstins` that no document shows now. One may be left over from a"
        " value that was misread and then corrected."
    )
    pan: str


class DocumentVendorOut(BaseModel):
    status: LinkStatus
    vendor: VendorOut | None = Field(description="The vendor it is linked to.")
    linked_via: LinkedVia | None
    linked_by: str | None = Field(description="Only if a person linked it.")
    linked_at: datetime | None
    printed_name: str | None
    printed_gstin: str | None = Field(description="As printed, also if it isn't valid.")
    usable_gstin: str | None = Field(
        description="Only if it is valid, and was found on the page or given by a person."
    )
    gstin_on_page: bool = Field(
        description="False: nobody can see `usable_gstin` in the document's text. Then it can find"
        " a vendor, but is never added to one."
    )
    gstin_to_add: str | None = Field(
        description="Linking adds this one to the vendor, so only a Finance Manager can link."
    )
    suggestions: list[SuggestionOut] = Field(description="Best first. Never linked by itself.")
    to_confirm: Accepted | None = Field(
        description="What a Finance Manager accepts by confirming. Send it back unchanged to"
        " `POST /documents/{id}/vendor/confirm`. Null: there is nothing to confirm."
    )
    look_alikes: list[VendorOut] = Field(
        description="Confirmed vendors with a name like the one in `to_confirm`, but another PAN,"
        " so another company. A warning: it blocks nothing."
    )
    can_link: bool = Field(
        description="Can a person link it to a confirmed vendor now, or change an earlier choice?"
    )


Reason = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=1000, pattern=r"^[^\x00]*$")
]
Confirmer = Annotated[Principal, Depends(require(Permission.CONFIRM_VENDOR))]


# ---- See it ----


def _vendor(db: Session, vendor: Vendor) -> VendorOut:
    return VendorOut(
        id=vendor.id,
        name=vendor.name,
        status=VendorStatus(vendor.status),
        gstins=vendors.identifiers_of(db, vendor, "gstin"),
        pan=next(iter(vendors.identifiers_of(db, vendor, "pan")), None),
        confirmed_by=_name(db, vendor.confirmed_by),
        confirmed_at=vendor.confirmed_at,
    )


def _name(db: Session, user_id: UUID | None) -> str | None:
    return db.scalar(select(User.display_name).where(User.id == user_id)) if user_id else None


def _linked(db: Session, document: Document) -> Vendor | None:
    return (
        db.get(Vendor, document.vendor_id, populate_existing=True) if document.vendor_id else None
    )


def _to_confirm(db: Session, printed: Printed, vendor: Vendor | None) -> Accepted | None:
    """`vendor`: the one it is linked to, or the known company that its GSTIN belongs to."""
    if vendor is None or vendor.status == "confirmed" or printed.usable_gstin is None:
        return None
    known = vendors.identifiers_of(db, vendor, "gstin")
    if printed.usable_gstin not in known and printed.gstin_to_add is None:
        return None
    gstins = sorted({*known, printed.usable_gstin})
    return Accepted(
        vendor_id=vendor.id, name=vendor.name, gstins=gstins,
        gstins_on_no_document=vendors.on_no_document(db, gstins),
        pan=pan_of(printed.usable_gstin),
    )  # fmt: skip


def _is_decided(db: Session, document: Document) -> bool:
    """A final decision keeps the vendor it was based on. An order or a receipt can still get its
    first vendor, or have it confirmed, because other invoices may be waiting for it."""
    if document.doc_type != "invoice" and document.vendor_linked_via != "person":
        return False
    return bool(db.scalar(select(exists(runs.decided_invoices(db, document)))))


def _same_company(db: Session, printed: Printed, vendor: Vendor) -> bool:
    return printed.usable_gstin is None or pan_of(printed.usable_gstin) in vendors.identifiers_of(
        db, vendor, "pan"
    )


def _show(db: Session, document: Document) -> DocumentVendorOut:
    printed = vendors.printed_on(db, document)
    vendor = _linked(db, document)
    found = [] if vendor or printed is None else vendors.suggestions(db, printed)
    if vendor:
        status = LinkStatus.CONFIRMED if vendor.status == "confirmed" else LinkStatus.NOT_CONFIRMED
    else:
        status = LinkStatus.SUGGESTED if found else LinkStatus.NONE
    is_open = printed is not None and not _is_decided(db, document)
    company = vendor or next((v for v, because in found if because == "same_pan"), None)
    if printed is None or not is_open:
        can_link = False
    elif printed.usable_gstin:  # only to its own company
        can_link = vendor is None and company is not None and company.status == "confirmed"
    else:
        can_link = document.vendor_linked_via != "gstin"
    to_confirm = _to_confirm(db, printed, company) if printed and is_open else None
    look_alikes = (
        vendors.similar_names(db, to_confirm.name, other_than=to_confirm.vendor_id)
        if to_confirm
        else []
    )
    return DocumentVendorOut(
        status=status,
        vendor=_vendor(db, vendor) if vendor else None,
        linked_via=LinkedVia(document.vendor_linked_via) if document.vendor_linked_via else None,
        linked_by=_name(db, document.vendor_linked_by),
        linked_at=document.vendor_linked_at,
        printed_name=printed.name if printed else None,
        printed_gstin=printed.gstin if printed else None,
        usable_gstin=printed.usable_gstin if printed else None,
        gstin_on_page=printed is not None and printed.gstin_on_page,
        gstin_to_add=printed.gstin_to_add if printed else None,
        suggestions=[
            SuggestionOut(vendor=_vendor(db, v), because=Because(because)) for v, because in found
        ],
        to_confirm=to_confirm,
        look_alikes=[_vendor(db, vendor) for vendor in look_alikes],
        can_link=can_link,
    )


@router.get(
    f"{UPLOAD_PATH}/{{document_id}}/vendor",
    summary="Get the vendor of a document",
    dependencies=[can_read],
    responses=error_responses(401, 403, 404, 422),
)
def get_document_vendor(db: Db, document_id: UUID) -> DocumentVendorOut:
    """The vendor it is linked to, or suggestions, beside what the document prints."""
    return _show(db, find_document(db, document_id))


@router.get(
    "/api/v1/vendors",
    summary="Find a confirmed vendor",
    dependencies=[can_read],
    responses=error_responses(401, 403, 422),
)
def find_vendors(
    db: Db,
    q: Annotated[
        str,
        StringConstraints(strip_whitespace=True, max_length=100, pattern=r"^[^\x00]*$"),
        Query(description="Part of a name or of a GSTIN, in any case"),
    ] = "",
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> VendorList:
    """To choose the vendor of a document. By name. Vendors that nobody has confirmed are left
    out."""
    return VendorList(items=[_vendor(db, vendor) for vendor in vendors.search(db, q, limit)])


# ---- Change it ----


def _open(db: Session, document_id: UUID) -> tuple[Document, Printed]:
    """The document as it is now. Until this request ends, nobody else can change its vendor or
    decide its invoices."""
    document = find_document(db, document_id)
    vendors.lock(db, document.org_id)
    runs.lock_order_of(db, document)
    db.refresh(document)
    printed = vendors.printed_on(db, document)
    if printed is None:
        raise ApiError(409, "not_read_yet", "This document hasn't been read yet")
    if _is_decided(db, document):
        raise ApiError(
            409,
            "already_decided",
            "This invoice, or one that uses this document, is already decided",
        )
    return document, printed


def _changed() -> ApiError:
    return ApiError(409, "vendor_changed", "The vendor changed. Look at it again")


def _saved(
    db: Session, document: Document, user: User, vendor: Vendor, before: UUID | None, action: str,
    gstin_added: bool, reason: str | None,
) -> DocumentVendorOut:  # fmt: skip
    audit.record(
        db,
        action,
        entity_type="document",
        entity_id=document.id,
        org_id=document.org_id,
        actor=user,
        before={"vendor_id": str(before) if before else None},
        after={"vendor_id": str(vendor.id), "gstin_added": gstin_added, "reason": reason},
    )
    db.flush()
    db.refresh(document)
    result = _show(db, document)
    db.commit()
    return result


class LinkIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    vendor_id: UUID = Field(description="A confirmed vendor.")
    current_vendor_id: UUID | None = Field(
        description="The vendor you see on the document now. Null: none."
    )
    add_gstin: str | None = Field(
        default=None,
        description="The document's `gstin_to_add`, if it has one: it is added to the vendor, so"
        " the next invoice links by itself. Only a Finance Manager can do that.",
    )
    reason: Reason | None = None


@router.post(
    f"{UPLOAD_PATH}/{{document_id}}/vendor/link",
    summary="Link a document to a confirmed vendor",
    responses=error_responses(401, 403, 404, 409, 422),
)
def link_vendor(
    db: Db, principal: Corrector, user: CurrentUser, document_id: UUID, body: LinkIn
) -> DocumentVendorOut:
    """Only a logged-in person. An earlier choice of a person can be changed until an invoice
    with this document is finally decided. The affected invoices are checked again.

    409: `vendor_changed` (look again first) · `different_company` (the document's GSTIN has
    another PAN) · `linked_by_gstin` · `already_linked` · `vendor_not_confirmed` ·
    `already_decided` · `not_read_yet`. 404: no such vendor or document.
    """
    document, printed = _open(db, document_id)
    vendor = db.scalar(select(Vendor).where(Vendor.id == body.vendor_id))
    if vendor is None:
        raise ApiError(404, "not_found", "Not found")
    if document.vendor_id != body.current_vendor_id:
        raise _changed()
    if not _same_company(db, printed, vendor):
        raise ApiError(
            409, "different_company",
            "The GSTIN on this document has a different PAN, so it is another company. It can't be"
            " linked to this vendor. A Finance Manager can confirm it as a new vendor",
        )  # fmt: skip
    if document.vendor_linked_via == "gstin":
        raise ApiError(409, "linked_by_gstin", "This document is linked by its GSTIN")
    if document.vendor_id == vendor.id:
        raise ApiError(409, "already_linked", "This document is already linked to this vendor")
    if vendor.status != "confirmed":
        raise ApiError(409, "vendor_not_confirmed", "This vendor must be confirmed first")

    if printed.usable_gstin and vendors.by_identifier(db, "gstin", printed.usable_gstin):
        raise _changed()  # its own job is about to link it
    gstin = printed.gstin_to_add
    if body.add_gstin != gstin:
        raise _changed()
    if gstin:
        if not is_allowed(Role(user.role), Permission.CONFIRM_VENDOR):
            raise ApiError(403, "forbidden", "Only a Finance Manager can add a GSTIN to a vendor")
        vendors.add_identifier(db, vendor, "gstin", gstin)
    before = document.vendor_id
    vendors.set_vendor(document, vendor, user.id, body.reason or None)
    db.flush()
    if gstin:
        vendors.check_again(db, document, vendor, [gstin])
    else:  # nothing changed for the vendor's other documents
        vendors.check_documents(db, document.org_id, {document.id})
    return _saved(
        db,
        document,
        user,
        vendor,
        before,
        "document.vendor_linked",
        gstin is not None,
        body.reason or None,
    )


class ConfirmIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    accepted: Accepted = Field(description="`to_confirm`, exactly as you saw it.")
    reason: Reason | None = None


@router.post(
    f"{UPLOAD_PATH}/{{document_id}}/vendor/confirm",
    summary="Confirm the new vendor of a document",
    responses=error_responses(401, 403, 404, 409, 422),
)
def confirm_vendor(
    db: Db, principal: Confirmer, user: CurrentUser, document_id: UUID, body: ConfirmIn
) -> DocumentVendorOut:
    """Only a logged-in Finance Manager. Saves exactly the name, GSTINs and PAN in `accepted`, and
    checks every waiting invoice of this vendor again.

    409: `vendor_changed` (someone else confirmed it, or a value is different now) ·
    `already_decided` · `not_read_yet`.
    """
    document, printed = _open(db, document_id)
    gstin = printed.usable_gstin
    vendor = _linked(db, document)
    if vendor is None and gstin:
        vendor = vendors.company_of(db, gstin)
    accepted = _to_confirm(db, printed, vendor)
    if vendor is None or gstin is None or accepted is None or accepted != body.accepted:
        raise _changed()

    vendor.status = "confirmed"
    vendor.confirmed_by = user.id
    vendor.confirmed_at = func.now()
    vendor.confirm_reason = body.reason or None
    is_new = vendors.by_identifier(db, "gstin", gstin) is None
    if is_new:
        vendors.add_identifier(db, vendor, "gstin", gstin)
    before = document.vendor_id
    if before is None:
        vendors.set_vendor(document, vendor, user.id, body.reason or None)
    db.flush()
    vendors.check_again(db, document, vendor, accepted.gstins)
    return _saved(
        db, document, user, vendor, before, "vendor.confirmed", is_new, body.reason or None
    )
