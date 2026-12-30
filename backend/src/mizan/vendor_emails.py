"""An email to the vendor about an invoice's result: draft it, change it, confirm it and send it.
Nothing here changes the result or a decision, and nothing here calls Google: the worker sends."""

from collections.abc import Sequence
from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends
from fastapi import Request as HttpRequest
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import Select, exists, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from mizan import audit, vendor_contacts
from mizan.auth import CurrentUser, Principal, require
from mizan.db import Db
from mizan.documents import UPLOAD_PATH, find_document, names_of
from mizan.emails import draft, sending, write
from mizan.emails.facts import About, Advice, AskFirst, Before, advise
from mizan.emails.sending import EmailError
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
    error: EmailError | None = Field(description="Only when `failed` or `unknown`: why.")
    cannot_send: EmailError | None = Field(
        description="What would stop it now. Null: nothing, or it has gone out already."
    )
    sent_before: bool = Field(
        description="Another email about this invoice has been sent. Sending needs `send_another`."
    )
    settle_first: bool = Field(
        description="Another email about this invoice is on its way or `unknown`, so it may have"
        " been sent. Until that is settled, this one can't be sent."
    )
    created_by: str
    created_at: datetime
    confirmed_by: str | None
    confirmed_at: datetime | None
    sent_by: str | None = Field(description="Who pressed Send.")
    sent_at: datetime | None


class EmailsOut(BaseModel):
    run_id: UUID | None = Field(description="The newest result. Null: not checked yet.")
    about: About | None = Field(
        description="What an email about this result says, collected by code. Null: write none now."
    )
    cannot_write: EmailError | None = Field(
        description="`decided_and_changed`: the invoice was decided, and something has changed"
        " since. No email can be drafted or sent. Null: nothing stops it."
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


def _show(db: Session, http: HttpRequest, row: EmailMessage, user: User) -> EmailOut:
    newest = runs.current(db, row.invoice_id)
    contact = db.get(VendorContact, row.contact_id) if row.contact_id else None
    has_ended = row.body is not None
    people = [row.created_by, row.confirmed_by, row.sent_by]
    names = names_of(db, [person for person in people if person])
    can_go = row.state in EDITABLE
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
        error=EmailError(row.error) if row.error else None,
        cannot_send=_refusal(db, http, row) if can_go else None,
        sent_before=_is_another(db, row, [EmailState.SENT]),
        settle_first=_is_another(db, row, _MAYBE_SENT),
        created_by=names[row.created_by], created_at=row.created_at,
        confirmed_by=names[row.confirmed_by] if row.confirmed_by else None,
        confirmed_at=row.confirmed_at,
        sent_by=names[row.sent_by] if row.sent_by else None, sent_at=row.sent_at,
    )  # fmt: skip


def _refusal(db: Session, http: HttpRequest, row: EmailMessage) -> EmailError | None:
    state = http.app.state
    return sending.refusal(db, row, state.google, state.allowed_recipients)


_MAYBE_SENT = (EmailState.QUEUED, EmailState.SENDING, EmailState.UNKNOWN)


def _is_another(db: Session, row: EmailMessage, states: Sequence[EmailState]) -> bool:
    """Of this invoice, whichever result it is about."""
    other = exists().where(
        EmailMessage.invoice_id == row.invoice_id,
        EmailMessage.id != row.id,
        EmailMessage.state.in_(states),
    )
    return bool(db.scalar(select(other)))


def _unknown_numbers(row: EmailMessage) -> list[str]:
    about = About.model_validate(row.about)
    return write.numbers_not_in_case(row.subject, row.text or "", about, row.reference)


@router.get(
    "",
    summary="See the emails about an invoice, and what a new one would be about",
    responses=error_responses(401, 403, 404, 422),
)
def list_emails(
    db: Db, http: HttpRequest, user: CurrentUser, principal: Reader, document_id: UUID
) -> EmailsOut:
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
        run_id=run.id if run else None, about=advice.about,
        cannot_write=sending.cannot_write(db, invoice, run) if invoice and run else None,
        proposed_request=advice.proposed,
        ask_first=advice.ask_first, before=advice.before,
        recipients=[RecipientOut(id=contact.id, email=contact.email) for contact, _ in contacts],
        emails=[_show(db, http, row, user) for row in emails],
    )  # fmt: skip


# ---- Write it ----


def _newest_result(
    db: Session, document: Document, invoice: Invoice, run_id: UUID
) -> ReconciliationRun:
    """The result, if it is still the newest and true. Else 409."""
    run = runs.current(db, invoice.id)
    if run is None or run.id != run_id:
        raise ApiError(409, "newer_result", "This invoice was checked again. Look at the result")
    if stopped := sending.cannot_write(db, invoice, run):
        raise ApiError(409, stopped.value, _REFUSED[stopped])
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
    db: Db, http: HttpRequest, principal: Sender, user: CurrentUser, document_id: UUID,
    body: EmailIn,
) -> EmailOut:  # fmt: skip
    """Only a logged-in AP Executive or Finance Manager. The worker writes the text: read it with
    GET until `state` isn't `writing`. There is always a draft, also if the AI is down. If there is
    an email about this result that wasn't sent, you get that one.

    409: `newer_result` · `check_waiting` · `decided_and_changed` · `not_checked_yet` ·
    `ask_first` (the vendor can't solve this) · `not_an_address_of_the_vendor`.
    """
    document, invoice = _invoice(db, document_id)
    if invoice is None:
        raise ApiError(409, "not_checked_yet", "This invoice hasn't been checked yet")
    run = _newest_result(db, document, invoice, body.run_id)
    if there := db.scalar(_unsent(run)):
        return _show(db, http, there, user)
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
    shown = _show(db, http, row, user)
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
    db: Db, http: HttpRequest, principal: Sender, user: CurrentUser, document_id: UUID,
    email_id: UUID, body: EmailChange,
) -> EmailOut:  # fmt: skip
    """Only a logged-in AP Executive or Finance Manager. What you leave out stays. Any change takes
    a confirmation away. The answer names numbers that aren't in the case.

    409: `email_changed` (look at it again) · `not_editable` (it is being written or sent, was sent,
    or may have been) · `not_an_address_of_the_vendor` · with `request`: `newer_result`,
    `check_waiting` and `decided_and_changed`.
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
    row.sent_by = row.sending_at = None
    row.version += 1
    if body.request:
        _newest_result(db, document, invoice, row.run_id)
        row.request, row.state, row.text = body.request, EmailState.WRITING, None
        row.written_by = row.template_because = row.model = row.prompt_version = None
        draft.queue(db, row)
        _audit(db, principal, user, "email.drafted", row, request=row.request)
    db.flush()
    shown = _show(db, http, row, user)
    db.commit()
    return shown


# ---- Confirm it and send it ----


class ConfirmEmailIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = Field(ge=1, description="The email's `version`.")
    sha256: str = Field(max_length=64, description="Of the `preview` that you have read.")
    numbers_seen: bool = Field(
        default=False, description="You have seen `numbers_not_in_case`. Needed if there are any."
    )


@router.post(
    "/{email_id}/confirm",
    summary="Confirm an email exactly as the preview shows it",
    responses=error_responses(401, 403, 404, 409, 422),
)
def confirm_email(
    db: Db, http: HttpRequest, principal: Sender, user: CurrentUser, document_id: UUID,
    email_id: UUID, body: ConfirmEmailIn,
) -> EmailOut:  # fmt: skip
    """Only a logged-in AP Executive or Finance Manager, who signs it. This sends nothing.

    409: `email_changed` (look at it again) · `not_editable` · `no_recipient` · `numbers_not_seen`.
    """
    _, _, row = _find(db, document_id, email_id)
    if row.state not in EDITABLE:
        raise ApiError(409, "not_editable", "This email can't be confirmed now")
    if row.state == EmailState.DRAFT:
        _confirm(db, principal, user, row, body)
    elif row.sha256 != body.sha256 or row.version != body.version:
        raise _changed()
    shown = _show(db, http, row, user)
    db.commit()
    return shown


def _changed() -> ApiError:
    return ApiError(409, "email_changed", "This email has changed. Look at it again")


def _confirm(
    db: Session, principal: Principal, user: User, row: EmailMessage, seen: ConfirmEmailIn
) -> None:
    if row.version != seen.version:
        raise _changed()
    preview = _preview(db, row, user)
    if preview is None or preview.recipient is None:
        raise ApiError(409, "no_recipient", "Choose an address of the vendor first")
    if preview.sha256 != seen.sha256:
        raise _changed()
    numbers = _unknown_numbers(row)
    if numbers and not seen.numbers_seen:
        raise ApiError(
            409, "numbers_not_seen", "The email has numbers that aren't in the case. Look at them"
        )
    row.recipient, row.body, row.sha256 = preview.recipient, preview.body, preview.sha256
    row.confirmed_by, row.confirmed_at = user.id, func.now()
    row.state = EmailState.CONFIRMED
    row.version += 1
    db.flush()
    # How many, and not which: a person's own text may hold anything.
    _audit(db, principal, user, "email.confirmed", row, sha256=row.sha256, own_numbers=len(numbers))


class SendIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sha256: str = Field(max_length=64, description="Of the email that was confirmed.")
    send_another: bool = Field(
        default=False, description="Needed if `sent_before`: yes, send a second one."
    )


_REFUSED: dict[EmailError, str] = {
    EmailError.OUT_OF_DATE: "This result is out of date. Look at the new one first",
    EmailError.DECIDED_AND_CHANGED: "This invoice was already decided, and something has changed"
    " since. Mizan can't write this email: contact the supplier yourself.",
    EmailError.ADDRESS_REMOVED: "This address was removed from the vendor",
    EmailError.ADDRESS_NOT_ALLOWED: "This installation isn't allowed to send to this address",
    EmailError.GOOGLE_NOT_CONNECTED: "Google isn't connected. An administrator can connect it",
}


@router.post(
    "/{email_id}/send",
    status_code=202,
    summary="Send a confirmed email",
    responses=error_responses(401, 403, 404, 409, 422),
)
def send_email(
    db: Db, http: HttpRequest, principal: Sender, user: CurrentUser, document_id: UUID,
    email_id: UUID, body: SendIn,
) -> EmailOut:  # fmt: skip
    """Only a logged-in AP Executive or Finance Manager. The worker sends it, once: read it with GET
    until `state` is `sent`, `failed` or `unknown`. A second click on the same email does nothing.

    409: `not_confirmed` · `email_changed` · `maybe_sent` (it is `unknown`, or another one about
    this invoice is `queued`, `sending` or `unknown`: settle that first) · `already_sent` (another
    one about this invoice: send `send_another`) · `out_of_date` · `decided_and_changed` ·
    `address_removed` · `address_not_allowed` · `google_not_connected`.
    """
    # Two emails of one invoice, also about two results, wait for each other here.
    db.scalar(
        select(Invoice.id).where(Invoice.document_id == document_id).with_for_update(key_share=True)
    )
    _, _, row = _find(db, document_id, email_id)
    if row.state in (EmailState.WRITING, EmailState.DRAFT):
        raise ApiError(409, "not_confirmed", "Confirm this email first")
    if row.sha256 != body.sha256:
        raise _changed()
    if row.state == EmailState.UNKNOWN:
        raise ApiError(
            409,
            "maybe_sent",
            "This email may have been sent. Look in the Sent folder first",
        )
    if row.state in EDITABLE:  # else it is on its way, or was sent: another click
        if stopped := _refusal(db, http, row):
            raise ApiError(409, stopped.value, _REFUSED[stopped])
        if _is_another(db, row, _MAYBE_SENT):
            raise ApiError(
                409,
                "maybe_sent",
                "An earlier email about this invoice may have been sent. Settle that one first",
            )
        if _is_another(db, row, [EmailState.SENT]) and not body.send_another:
            raise ApiError(
                409, "already_sent", "An email about this invoice was sent already. Send another?"
            )
        row.state, row.error, row.sent_by = EmailState.QUEUED, None, user.id
        row.settled_by = row.settled_at = None
        row.version += 1
        db.flush()
        sending.queue(db, row)
        more: dict[str, Any] = {"another": True} if body.send_another else {}
        _audit(db, principal, user, "email.send_requested", row, **more)
    shown = _show(db, http, row, user)
    db.commit()
    return shown


class SettleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = Field(ge=1, description="The email's `version`.")
    was_sent: bool = Field(description="Did you find it in the Sent folder, by its reference?")


@router.post(
    "/{email_id}/settle",
    summary="Say whether an unknown email was sent",
    responses=error_responses(401, 403, 404, 409, 422),
)
def settle_email(
    db: Db, http: HttpRequest, principal: Sender, user: CurrentUser, document_id: UUID,
    email_id: UUID, body: SettleIn,
) -> EmailOut:  # fmt: skip
    """Only a logged-in AP Executive or Finance Manager. If it wasn't sent it becomes `failed`, and
    a person may send it again. 409 `not_unknown`: somebody has said so already."""
    _, _, row = _find(db, document_id, email_id)
    if row.state != EmailState.UNKNOWN or row.version != body.version:
        raise ApiError(409, "not_unknown", "Somebody has settled this already")
    if body.was_sent:
        row.state, row.error, row.sent_at = EmailState.SENT, None, row.sending_at
    else:
        row.state, row.error = EmailState.FAILED, EmailError.NOT_SENT
    row.settled_by, row.settled_at = user.id, func.now()
    row.version += 1
    db.flush()
    _audit(db, principal, user, "email.settled", row, was_sent=body.was_sent)
    shown = _show(db, http, row, user)
    db.commit()
    return shown
