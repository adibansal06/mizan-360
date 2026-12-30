"""The email addresses of a vendor. Only a Finance Manager adds or removes one, and an email can go
to no other. An address that is printed on a document is never taken over: whoever made the document
up could have printed their own."""

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from mizan import audit
from mizan.auth import CurrentUser, Principal, require
from mizan.db import Db
from mizan.errors import ApiError, error_responses
from mizan.models import User, Vendor, VendorContact
from mizan.policy import Permission

router = APIRouter(prefix="/api/v1/vendors/{vendor_id}/contacts", tags=["vendors"])

Reader = Annotated[Principal, Depends(require(Permission.READ_RECORDS))]
Editor = Annotated[Principal, Depends(require(Permission.EDIT_VENDOR_CONTACTS))]

_LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?"
_PART = r"[A-Za-z0-9_%+'-]+"
Address = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, to_lower=True, max_length=254,
        # One plain address. No name before it, no second one, and no line break.
        pattern=rf"^{_PART}(?:\.{_PART})*@(?:{_LABEL}\.)+{_LABEL}$",
    ),
]  # fmt: skip


class ContactOut(BaseModel):
    id: UUID
    email: str
    added_by: str
    added_at: datetime


class ContactList(BaseModel):
    items: list[ContactOut] = Field(description="The oldest first. Removed ones aren't listed.")


class ContactIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: Address = Field(description="One plain address. It is saved in small letters.")


def in_use(db: Session, vendor_id: UUID) -> list[tuple[VendorContact, str]]:
    """Each with the name of who added it."""
    found = db.execute(
        select(VendorContact, User.display_name)
        .join(User, User.id == VendorContact.added_by)
        .where(VendorContact.vendor_id == vendor_id, VendorContact.removed_at.is_(None))
        .order_by(VendorContact.added_at, VendorContact.id)
    )
    return [(contact, name) for contact, name in found]


def _show(db: Session, vendor_id: UUID) -> ContactList:
    return ContactList(
        items=[
            ContactOut(id=row.id, email=row.email, added_by=name, added_at=row.added_at)
            for row, name in in_use(db, vendor_id)
        ]
    )


def _vendor(db: Session, vendor_id: UUID) -> Vendor:
    vendor = db.scalar(select(Vendor).where(Vendor.id == vendor_id))
    if vendor is None:
        raise ApiError(404, "not_found", "Not found")
    return vendor


@router.get(
    "",
    summary="List a vendor's email addresses",
    responses=error_responses(401, 403, 404, 422),
)
def list_contacts(db: Db, user: CurrentUser, principal: Reader, vendor_id: UUID) -> ContactList:
    """Only a logged-in person."""
    return _show(db, _vendor(db, vendor_id).id)


@router.post(
    "",
    status_code=201,
    summary="Add an email address to a vendor",
    responses=error_responses(401, 403, 404, 409, 422),
)
def add_contact(
    db: Db, principal: Editor, user: CurrentUser, vendor_id: UUID, body: ContactIn
) -> ContactList:
    """Only a logged-in Finance Manager. 409 `vendor_not_confirmed`: confirm the vendor first.
    An address that the vendor has already is no error."""
    vendor = _vendor(db, vendor_id)
    if vendor.status != "confirmed":
        raise ApiError(409, "vendor_not_confirmed", "This vendor must be confirmed first")
    added = db.scalar(
        insert(VendorContact)
        .values(vendor_id=vendor.id, email=body.email, added_by=user.id)
        .on_conflict_do_nothing(
            index_elements=["org_id", "vendor_id", "email"],
            index_where=VendorContact.removed_at.is_(None),
        )
        .returning(VendorContact.id)
    )
    if added:
        _audit(db, principal, user, "vendor.contact_added", vendor.id, added)
    shown = _show(db, vendor.id)
    db.commit()
    return shown


@router.delete(
    "/{contact_id}",
    summary="Remove an email address from a vendor",
    responses=error_responses(401, 403, 404, 422),
)
def remove_contact(
    db: Db, principal: Editor, user: CurrentUser, vendor_id: UUID, contact_id: UUID
) -> ContactList:
    """Only a logged-in Finance Manager. No email can go there any more, not even one that a person
    has confirmed already."""
    contact = db.scalar(
        select(VendorContact)
        .where(
            VendorContact.id == contact_id, VendorContact.vendor_id == vendor_id,
            VendorContact.removed_at.is_(None),
        )
        .with_for_update()
    )  # fmt: skip
    if contact is None:
        raise ApiError(404, "not_found", "Not found")
    contact.removed_by, contact.removed_at = user.id, func.now()
    db.flush()
    _audit(db, principal, user, "vendor.contact_removed", vendor_id, contact.id)
    shown = _show(db, vendor_id)
    db.commit()
    return shown


def _audit(
    db: Session, principal: Principal, user: User, action: str, vendor_id: UUID, contact_id: UUID
) -> None:
    """Without the address: `contact_id` finds it, for whoever may see it."""
    audit.record(
        db, action, entity_type="vendor", entity_id=vendor_id, org_id=principal.org_id, actor=user,
        after={"contact_id": str(contact_id)},
    )  # fmt: skip
