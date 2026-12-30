"""An email to the vendor about an invoice's result: draft it, change it, and see it. Nothing here
changes the result or a decision."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import Select, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from mizan import audit, vendor_contacts
from mizan.auth import CurrentUser, Principal, require
from mizan.db import Db
from mizan.documents import UPLOAD_PATH, find_document, names_of
from mizan.emails import draft, write
from mizan.emails.facts import About, Advice, AskFirst, Before, advise
from mizan.emails.states import EDITABLE, EmailState, Request, TemplateBecause
from mizan.errors import ApiError, error_responses
from mizan.models import (
    Document,
    EmailMessage,
    Invoice,
    ReconciliationRun,
    User,
    VendorContact,
)
from mizan.policy import Permission, Role, is_allowed
from mizan.reconciliation import runs

router = APIRouter(prefix=f"{UPLOAD_PATH}/{{document_id}}/emails", tags=["emails"])

Sender = Annotated[Principal, Depends(require(Permission.SEND_EMAIL))]
Reader = Annotated[Principal, Depends(require(Permission.READ_RECORDS))]


class RecipientOut(BaseModel):
    id: UUID
    email: str


class PreviewOut(BaseModel):
    """The email exactly as it goes out."""

    recipient: str | None = Field(description="Null: nobody has chosen one.")
    subject: str
    body: str
    sha256: str | None = Field(
        description="Over these three. Send it back to confirm, and to send. Null without a"
        " recipient."
    )


class EmailOut(BaseModel):
    id: UUID
    run_id: UUID = Field(description="The result that it is about.")
    out_of_date: bool = Field(description="There is a newer result, so it can't be sent.")
    reference: str = Field(description="It stands in the subject and in the text.")
    state: EmailState = Field(
        description="`writing`: ask again soon · `queued`: Gmail hasn't been called yet · `failed`:"
        " it wasn't sent · `unknown`: it may have been sent, and Mizan never sends it again by"
        " itself."
    )
    version: int = Field(description="Send it with a change.")
    request: Request
    recipient: RecipientOut | None
    subject: str
    text: str | None = Field(
        description="Between the greeting and the list of facts. Null while it is written."
    )
    written_by: Literal["ai", "template"] | None = Field(
        description="Who wrote the first version of the text. `template`: Mizan's own fixed text."
    )
    template_because: TemplateBecause | None
    numbers_not_in_case: list[str] = Field(
        description="In the subject or the text, but not in the case. A warning: a person may know"
        " more."
    )
    preview: PreviewOut | None = Field(description="Null while it is written.")
    created_by: str
    created_at: datetime


class EmailsOut(BaseModel):
    run_id: UUID | None = Field(description="The newest result. Null: not checked yet.")
    about: About | None = Field(
        description="What an email about this result says, collected by code. Null: write none now."
    )
    proposed_request: Request | None
    ask_first: list[AskFirst] = Field(
        description="What your own team must look at. With `about`: as well as writing."
    )
    before: list[Before] = Field(description="Worth asking a colleague before you write.")
    recipients: list[RecipientOut] = Field(description="The vendor's addresses. No other works.")
    emails: list[EmailOut] = Field(description="The newest first, for every result.")


# ---- See it ----


def _invoice(db: Session, document_id: UUID) -> tuple[Document, Invoice | None]:
    document = find_document(db, document_id)
    if document.doc_type != "invoice":
        raise ApiError(404, "not_an_invoice", "Only an invoice has emails to its vendor")
    return document, db.scalar(select(Invoice).where(Invoice.document_id == document.id))


def _preview(db: Session, row: EmailMessage, user: User) -> PreviewOut | None:
    if row.text is None:
        return None
    if row.body is not None:  # as it was confirmed
        return PreviewOut(
            recipient=row.recipient, subject=row.subject, body=row.body, sha256=row.sha256
        )
    # Whoever confirms it signs it.
    signs = is_allowed(Role(user.role), Permission.SEND_EMAIL)
    person = user if signs else db.get_one(User, row.created_by)
    body = write.body(About.model_validate(row.about), row.text, row.reference, person.display_name)
    to = _address(db, row)
    return PreviewOut(
        recipient=to, subject=row.subject, body=body,
        sha256=write.sha256(to, row.subject, body) if to else None,
    )  # fmt: skip


def _address(db: Session, row: EmailMessage) -> str | None:
    """Null: none was chosen, or it was removed since."""
    return db.scalar(
        select(VendorContact.email).where(
            VendorContact.id == row.contact_id, VendorContact.removed_at.is_(None)
        )
    )


def _show(db: Session, row: EmailMessage, user: User) -> EmailOut:
    newest = runs.current(db, row.invoice_id)
    contact = db.get(VendorContact, row.contact_id) if row.contact_id else None
    has_ended = row.body is not None
    names = names_of(db, [row.created_by])
    return EmailOut(
        id=row.id, run_id=row.run_id, out_of_date=newest is None or newest.id != row.run_id,
        reference=row.reference, state=EmailState(row.state), version=row.version,
        request=Request(row.request),
        recipient=RecipientOut(id=contact.id, email=contact.email)
        if contact and (has_ended or contact.removed_at is None) else None,
        subject=row.subject, text=row.text,
        written_by=row.written_by,
        template_because=TemplateBecause(row.template_because) if row.template_because else None,
        numbers_not_in_case=_unknown_numbers(row),
        preview=_preview(db, row, user),
        created_by=names[row.created_by], created_at=row.created_at,
    )  # fmt: skip


def _unknown_numbers(row: EmailMessage) -> list[str]:
    about = About.model_validate(row.about)
    return write.numbers_not_in_case(row.subject, row.text or "", about, row.reference)


@router.get(
    "",
    summary="See the emails about an invoice, and what a new one would be about",
    responses=error_responses(401, 403, 404, 422),
)
def list_emails(db: Db, user: CurrentUser, principal: Reader, document_id: UUID) -> EmailsOut:
    """Only a logged-in person. 404 `not_an_invoice` for other documents."""
    document, invoice = _invoice(db, document_id)
    run = runs.current(db, invoice.id) if invoice else None
    advice = Advice(about=None, proposed=None, ask_first=[], before=[])
    if invoice and run:
        advice = advise(db, invoice, run)
    contacts = vendor_contacts.in_use(db, document.vendor_id) if document.vendor_id else []
    emails = db.scalars(
        select(EmailMessage)
        .where(EmailMessage.invoice_id == (invoice.id if invoice else None))
        .order_by(EmailMessage.created_at.desc(), EmailMessage.id)
    ).all()
    return EmailsOut(
        run_id=run.id if run else None, about=advice.about, proposed_request=advice.proposed,
        ask_first=advice.ask_first, before=advice.before,
        recipients=[RecipientOut(id=contact.id, email=contact.email) for contact, _ in contacts],
        emails=[_show(db, row, user) for row in emails],
    )  # fmt: skip


# ---- Write it ----


def _newest_result(
    db: Session, document: Document, invoice: Invoice, run_id: UUID
) -> ReconciliationRun:
    """The result, if it is still the newest and true. Else 409."""
    run = runs.current(db, invoice.id)
    if run is None or run.id != run_id:
        raise ApiError(409, "newer_result", "This invoice was checked again. Look at the result")
    check = runs.last_check(db, document)
    waits = check is not None and check.status in ("queued", "running")
    if waits or not runs.is_up_to_date(db, invoice, run):
        raise ApiError(
            409, "check_waiting",
            "Something on this order has changed, so this result is out of date. Wait for the new"
            " one",
        )  # fmt: skip
    return run


def _contact(db: Session, document: Document, contact_id: UUID) -> VendorContact:
    contact = db.scalar(
        select(VendorContact).where(
            VendorContact.id == contact_id, VendorContact.vendor_id == document.vendor_id,
            VendorContact.removed_at.is_(None),
        )
    )  # fmt: skip
    if contact is None:
        raise ApiError(
            409, "not_an_address_of_the_vendor",
            "This isn't an address of this vendor. A Finance Manager can add one",
        )  # fmt: skip
    return contact


def _unsent(run: ReconciliationRun) -> Select[EmailMessage]:
    """There is at most one."""
    return select(EmailMessage).where(
        EmailMessage.run_id == run.id, EmailMessage.state != EmailState.SENT
    )


class EmailIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: UUID = Field(description="The result you are looking at: `run_id`.")
    request: Request | None = Field(default=None, description="Null: the one that Mizan proposes.")
    contact_id: UUID | None = Field(default=None, description="One of `recipients`.")


@router.post(
    "",
    status_code=202,
    summary="Draft an email to the vendor",
    responses=error_responses(401, 403, 404, 409, 422),
)
def draft_email(
    db: Db, principal: Sender, user: CurrentUser, document_id: UUID, body: EmailIn
) -> EmailOut:
    """Only a logged-in AP Executive or Finance Manager. The worker writes the text: read it with
    GET until `state` isn't `writing`. There is always a draft, also if the AI is down. If there is
    an email about this result that wasn't sent, you get that one.

    409: `newer_result` · `check_waiting` · `not_checked_yet` · `ask_first` (the vendor can't solve
    this) · `not_an_address_of_the_vendor`.
    """
    document, invoice = _invoice(db, document_id)
    if invoice is None:
        raise ApiError(409, "not_checked_yet", "This invoice hasn't been checked yet")
    run = _newest_result(db, document, invoice, body.run_id)
    if there := db.scalar(_unsent(run)):
        return _show(db, there, user)
    advice = advise(db, invoice, run)
    if advice.about is None or advice.proposed is None:
        raise ApiError(
            409, "ask_first", "The vendor can't solve this. Your own team must look at it first"
        )
    contact = _contact(db, document, body.contact_id) if body.contact_id else None
    reference = write.new_reference()
    added = db.scalar(
        insert(EmailMessage)
        .values(
            invoice_id=invoice.id, run_id=run.id, contact_id=contact.id if contact else None,
            reference=reference, request=body.request or advice.proposed,
            state=EmailState.WRITING, about=advice.about.model_dump(mode="json"),
            subject=write.subject(advice.about, reference), created_by=user.id,
        )
        # Another click, or another tab, was first.
        .on_conflict_do_nothing(
            index_elements=["org_id", "run_id"], index_where=EmailMessage.state != "sent"
        )
        .returning(EmailMessage.id)
    )  # fmt: skip
    mine = select(EmailMessage).where(EmailMessage.id == added)
    row = db.scalars(mine if added else _unsent(run)).one()
    if added:
        draft.queue(db, row)
        _audit(db, principal, user, "email.drafted", row, request=row.request)
    shown = _show(db, row, user)
    db.commit()
    return shown


def _audit(
    db: Session, principal: Principal, user: User, action: str, row: EmailMessage, **more: object
) -> None:
    """Never the address, the subject or the text."""
    after = {"email_id": str(row.id), "reference": row.reference, "run_id": str(row.run_id)}
    audit.record(
        db, action, entity_type="invoice", entity_id=row.invoice_id, org_id=principal.org_id,
        actor=user, after={**after, **more},
    )  # fmt: skip


def _find(db: Session, document_id: UUID, email_id: UUID) -> tuple[Document, Invoice, EmailMessage]:
    """Locked, so two clicks wait for each other."""
    document, invoice = _invoice(db, document_id)
    row = db.scalar(
        select(EmailMessage)
        .where(EmailMessage.id == email_id, EmailMessage.invoice_id == invoice.id)
        .with_for_update()
        .execution_options(populate_existing=True)
        if invoice
        else select(EmailMessage).where(EmailMessage.id.is_(None))
    )
    if invoice is None or row is None:
        raise ApiError(404, "not_found", "Not found")
    return document, invoice, row


class EmailChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = Field(ge=1, description="The email's `version` that you have changed.")
    contact_id: UUID | None = Field(default=None, description="One of `recipients`.")
    subject: (
        Annotated[
            str,
            StringConstraints(
                strip_whitespace=True, min_length=1, max_length=write.LONGEST_SUBJECT,
                # One line: a line break could add a header of its own to the email.
                pattern=r"^[^\x00-\x1f\x7f\x85\u2028\u2029]+$",
            ),
        ] | None
    ) = None  # fmt: skip
    text: (
        Annotated[
            str,
            StringConstraints(
                strip_whitespace=True, min_length=1, max_length=5000, pattern=r"^[^\x00]+$"
            ),
        ] | None
    ) = None  # fmt: skip
    request: Request | None = Field(
        default=None, description="Another request: the text is written again, and yours is lost."
    )


@router.patch(
    "/{email_id}",
    summary="Change a draft",
    responses=error_responses(401, 403, 404, 409, 422),
)
def change_email(
    db: Db, principal: Sender, user: CurrentUser, document_id: UUID, email_id: UUID,
    body: EmailChange,
) -> EmailOut:  # fmt: skip
    """Only a logged-in AP Executive or Finance Manager. What you leave out stays. Any change takes
    a confirmation away. The answer names numbers that aren't in the case.

    409: `email_changed` (look at it again) · `not_editable` (it is being written or sent, was sent,
    or may have been) · `not_an_address_of_the_vendor` · with `request`: `newer_result` and
    `check_waiting`.
    """
    document, invoice, row = _find(db, document_id, email_id)
    if row.state not in EDITABLE:
        raise ApiError(409, "not_editable", "This email can't be changed now")
    if row.version != body.version:
        raise ApiError(409, "email_changed", "Somebody has changed this email. Look at it again")
    if body.contact_id:
        row.contact_id = _contact(db, document, body.contact_id).id
    if body.subject:
        row.subject = body.subject
    if body.text:
        row.text = body.text.replace("\r\n", "\n").replace("\r", "\n")
    row.state, row.error = EmailState.DRAFT, None
    row.recipient = row.body = row.sha256 = row.confirmed_by = row.confirmed_at = None
    row.version += 1
    if body.request:
        _newest_result(db, document, invoice, row.run_id)
        row.request, row.state, row.text = body.request, EmailState.WRITING, None
        row.written_by = row.template_because = row.model = row.prompt_version = None
        draft.queue(db, row)
        _audit(db, principal, user, "email.drafted", row, request=row.request)
    db.flush()
    shown = _show(db, row, user)
    db.commit()
    return shown
