"""Who did what with an invoice, and when: its audit entries, without what they hold.

`before` and `after` never leave this file. They can hold values or a person's data, so an entry is
only ever its action, who did it and when.
"""

from collections.abc import Mapping
from datetime import datetime
from enum import StrEnum
from uuid import UUID

import structlog
from fastapi import APIRouter
from pydantic import BaseModel, Field
from sqlalchemy import and_, or_, select

from mizan.db import Db
from mizan.documents import UPLOAD_PATH, find_document
from mizan.errors import error_responses
from mizan.models import AuditEvent, Invoice, User
from mizan.results import Reader

log = structlog.get_logger(__name__)
router = APIRouter(prefix=UPLOAD_PATH, tags=["results"])


class HistoryAction(StrEnum):
    """In the order in which they happen, for those that were saved at the same moment."""

    DOCUMENT_UPLOADED = "document_uploaded"
    DOCUMENT_RETRIED = "document_retried"
    DOCUMENT_CHECK_RETRIED = "document_check_retried"
    DOCUMENT_TYPE_CHOSEN = "document_type_chosen"
    DOCUMENT_FIELDS_CORRECTED = "document_fields_corrected"
    DOCUMENT_PAGE_MARKED_BLANK = "document_page_marked_blank"
    DOCUMENT_VENDOR_UNLINKED = "document_vendor_unlinked"
    DOCUMENT_VENDOR_LINKED = "document_vendor_linked"
    VENDOR_CONFIRMED = "vendor_confirmed"
    CASE_CLOSED = "case_closed"
    CASE_OPENED_AGAIN = "case_opened_again"
    INVESTIGATION_ASKED = "investigation_asked"
    EMAIL_DRAFTED = "email_drafted"
    EMAIL_CONFIRMED = "email_confirmed"
    EMAIL_SEND_REQUESTED = "email_send_requested"
    EMAIL_SENT = "email_sent"
    EMAIL_FAILED = "email_failed"
    EMAIL_UNKNOWN = "email_unknown"
    EMAIL_SETTLED_AS_SENT = "email_settled_as_sent"
    EMAIL_SETTLED_AS_NOT_SENT = "email_settled_as_not_sent"
    INVOICE_CLEARED = "invoice_cleared"
    INVOICE_APPROVE_AS_INVOICED = "invoice_approve_as_invoiced"
    INVOICE_APPROVE_WITH_ADJUSTMENT = "invoice_approve_with_adjustment"
    INVOICE_HOLD = "invoice_hold"
    INVOICE_REJECT = "invoice_reject"
    TRACKER_WRITTEN = "tracker_written"
    TRACKER_CONFLICT_RESOLVED = "tracker_conflict_resolved"


KNOWN: Mapping[str, HistoryAction] = {
    **{action.value.replace("_", ".", 1): action for action in HistoryAction},
    "email.settled": HistoryAction.EMAIL_SETTLED_AS_NOT_SENT,  # or as sent: see below
}
_ORDER = {action: n for n, action in enumerate(HistoryAction)}
# Mizan never starts these by itself, so without a person it was a client app.
_ONLY_ASKED_FOR = {
    HistoryAction.DOCUMENT_UPLOADED,
    HistoryAction.DOCUMENT_RETRIED,
    HistoryAction.DOCUMENT_CHECK_RETRIED,
    HistoryAction.DOCUMENT_TYPE_CHOSEN,
    HistoryAction.INVESTIGATION_ASKED,
}


class Who(StrEnum):
    PERSON = "person"
    PROGRAM = "program"
    MIZAN = "mizan"


class HistoryItem(BaseModel):
    action: HistoryAction
    who: Who = Field(description="`program`: a client app. `mizan`: Mizan did it by itself.")
    name: str | None = Field(description="Of the person. Null for the others.")
    at: datetime


class HistoryOut(BaseModel):
    items: list[HistoryItem] = Field(description="Oldest first.")


@router.get(
    "/{document_id}/history",
    summary="List who did what with a document",
    responses=error_responses(401, 403, 404, 422),
)
def get_history(db: Db, principal: Reader, document_id: UUID) -> HistoryOut:
    """For an invoice, also what happened to its result, its decisions and its emails. Never a
    value, a reason, an address or a text: only the action, who did it and when."""
    document = find_document(db, document_id)
    about = and_(AuditEvent.entity_type == "document", AuditEvent.entity_id == document.id)
    invoice_id = db.scalar(select(Invoice.id).where(Invoice.document_id == document.id))
    if invoice_id:
        about = or_(
            about, and_(AuditEvent.entity_type == "invoice", AuditEvent.entity_id == invoice_id)
        )
    rows = db.execute(
        select(AuditEvent, User.display_name)
        .outerjoin(User, User.id == AuditEvent.actor_user_id)
        .where(about)
    ).all()
    items = []
    for event, name in rows:
        action = KNOWN.get(event.action)
        if action is None:
            log.warning("unknown_audit_action", action=event.action)
            continue
        if event.action == "email.settled" and (event.after or {}).get("was_sent") is True:
            action = HistoryAction.EMAIL_SETTLED_AS_SENT
        who = Who.PERSON if name else Who.PROGRAM if action in _ONLY_ASKED_FOR else Who.MIZAN
        items.append(HistoryItem(action=action, who=who, name=name, at=event.created_at))
    return HistoryOut(items=sorted(items, key=lambda each: (each.at, _ORDER[each.action])))
