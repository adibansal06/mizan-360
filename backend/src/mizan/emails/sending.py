"""Sends one confirmed email, at most once.

`sending` is saved before Gmail is called. So whoever finds an email there can't know whether it
went out: it becomes `unknown`, and only a person who looks into the Sent folder can settle it.
Nothing here sends an email a second time by itself. Gmail has no key that would make a repeat
harmless.
"""

import base64
from collections.abc import Collection
from datetime import timedelta
from email import policy
from email.message import EmailMessage as Message
from enum import StrEnum
from uuid import UUID

import structlog
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from mizan import audit, google_connection, jobs
from mizan.emails import write
from mizan.emails.states import EmailState
from mizan.external import CallFailed
from mizan.google import GMAIL_SEND, Google
from mizan.google_connection import Calls, NeedsReconnect
from mizan.jobs import ClaimedJob, TransientError
from mizan.models import Document, EmailMessage, Invoice, ReconciliationRun, VendorContact
from mizan.reconciliation import runs

log = structlog.get_logger(__name__)

JOB = "email_send"
LEASE = timedelta(minutes=5)  # two calls to Google


class EmailError(StrEnum):
    """Why an email is `failed` or `unknown`, or can't be sent."""

    # Nothing was sent.
    OUT_OF_DATE = "out_of_date"
    DECIDED_AND_CHANGED = "decided_and_changed"  # it is never checked again
    ADDRESS_REMOVED = "address_removed"
    ADDRESS_NOT_ALLOWED = "address_not_allowed"
    GOOGLE_NOT_CONNECTED = "google_not_connected"
    NO_GMAIL_PERMISSION = "no_gmail_permission"
    GOOGLE_UNAVAILABLE = "google_unavailable"  # already when we asked for the permission
    EMAIL_CHANGED = "email_changed"
    NO_CONNECTION = "no_connection"  # the connection to Gmail never opened
    NOT_SENT = "not_sent"  # a person has looked
    # It may have been sent.
    NO_ANSWER = "no_answer"
    REFUSED_BY_GOOGLE = "refused_by_google"
    GMAIL_API_DISABLED = "gmail_api_disabled"
    WORKER_STOPPED = "worker_stopped"


# ---- What stops it. Asked when a person presses Send, and again just before Gmail is called ----


def cannot_write(db: Session, invoice: Invoice, run: ReconciliationRun) -> EmailError | None:
    """A decided invoice is never checked again. If something has changed since, its newest result
    is no longer true, and no new one will come."""
    if runs.is_decided(db, invoice) and not runs.is_up_to_date(db, invoice, run):
        return EmailError.DECIDED_AND_CHANGED
    return None


def refusal(
    db: Session, row: EmailMessage, google: Google, allowed: Collection[str]
) -> EmailError | None:
    """Null: it may go. Withdrawing an invoice (ADR-031) isn't built yet. When it is, a withdrawn
    invoice must be refused here."""
    invoice, document = db.execute(
        select(Invoice, Document)
        .join(Document, Document.id == Invoice.document_id)
        .where(Invoice.id == row.invoice_id)
    ).one()
    run = runs.current(db, invoice.id)
    check = runs.last_check(db, document)
    if run is None or run.id != row.run_id:
        return EmailError.OUT_OF_DATE
    if stopped := cannot_write(db, invoice, run):
        return stopped
    if (check is not None and check.status in ("queued", "running")) or not runs.is_up_to_date(
        db, invoice, run
    ):
        return EmailError.OUT_OF_DATE
    if row.contact_id is not None:  # a draft may have none yet
        address = db.scalar(
            select(VendorContact.email).where(
                VendorContact.id == row.contact_id,
                VendorContact.vendor_id == document.vendor_id,
                VendorContact.removed_at.is_(None),
            )
        )
        if address is None or (row.recipient is not None and row.recipient != address):
            return EmailError.ADDRESS_REMOVED
        if address not in allowed:
            return EmailError.ADDRESS_NOT_ALLOWED
    connection = google_connection.current(db)
    if connection is None or connection.status != "connected" or not google.is_set_up:
        return EmailError.GOOGLE_NOT_CONNECTED
    return None


# ---- The message ----


def message(recipient: str, subject: str, body: str) -> bytes:
    """Plain text to one address. Gmail adds the sender. Raises ValueError for a line break."""
    mail = Message(policy=policy.SMTP)
    mail["To"] = recipient
    mail["Subject"] = subject
    mail.set_content(body, subtype="plain", charset="utf-8", cte="quoted-printable")
    return mail.as_bytes()


# ---- The job ----


def queue(db: Session, row: EmailMessage) -> None:
    """In the caller's transaction, after the email's version has gone up."""
    payload = {"email_id": str(row.id), "version": row.version}
    jobs.enqueue(db, JOB, payload, org_id=row.org_id, key=f"{JOB}:{row.id}:{row.version}")


def _ours(db: Session, job: ClaimedJob) -> EmailMessage | None:
    """Locked. Null: this click has already come to an end."""
    row = db.scalars(
        select(EmailMessage)
        .where(EmailMessage.id == UUID(job.payload["email_id"]))
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one()
    is_open = row.state in (EmailState.QUEUED, EmailState.SENDING)
    return row if is_open and row.version == job.payload["version"] else None


def _end(
    db: Session, row: EmailMessage, state: EmailState, error: EmailError | None = None
) -> None:
    row.state, row.error = state, error
    row.version += 1
    if state == EmailState.SENT:
        row.sent_at = func.now()
    db.flush()
    after = {"email_id": str(row.id), "reference": row.reference, "because": error}
    audit.record(
        db, f"email.{state.value}", entity_type="invoice", entity_id=row.invoice_id,
        org_id=row.org_id, after={name: value for name, value in after.items() if value},
    )  # fmt: skip
    log.info("email_ended", state=state.value, because=error)


def send(db: Session, job: ClaimedJob, *, google: Google, allowed: Collection[str]) -> None:
    row = _ours(db, job)
    if row is None:
        return
    if row.state == EmailState.SENDING:  # a worker stopped in the middle
        return _end(db, row, EmailState.UNKNOWN, EmailError.WORKER_STOPPED)
    if (stopped := _stopped(db, row, google, allowed)) is not None:
        return _end(db, row, EmailState.FAILED, stopped)
    db.commit()  # no lock while Google is called

    # Everything that can fail before Gmail is called comes first, because then nothing was sent.
    engine = db.get_bind()
    assert isinstance(engine, Engine)  # noqa: S101 - narrows the type for mypy
    calls = Calls(engine, job.org_id, google)
    access, failed = _access(db, calls)

    jobs.hold(db, job)  # another worker may have taken over while we waited for Google
    row = _ours(db, job)
    if row is None:
        return
    if access is None:
        return _end(db, row, EmailState.FAILED, failed)
    if (stopped := _stopped(db, row, google, allowed)) is not None:
        return _end(db, row, EmailState.FAILED, stopped)
    assert row.recipient is not None and row.body is not None  # noqa: S101 - as confirmed
    raw = message(row.recipient, row.subject, row.body)
    row.state, row.error, row.sending_at = EmailState.SENDING, None, func.now()
    db.commit()

    state, error, message_id = _call_gmail(calls, access, raw)

    jobs.hold(db, job)
    row = _ours(db, job)
    if row is None:
        return
    row.provider_message_id = message_id
    _end(db, row, state, error)


def _stopped(
    db: Session, row: EmailMessage, google: Google, allowed: Collection[str]
) -> EmailError | None:
    stored = write.sha256(row.recipient or "", row.subject, row.body or "")
    if stored != row.sha256:
        return EmailError.EMAIL_CHANGED
    return refusal(db, row, google, allowed)


def _access(db: Session, calls: Calls) -> tuple[str | None, EmailError | None]:
    """A token for Gmail, or why there is none."""
    try:
        return google_connection.access_token(db, calls, GMAIL_SEND), None
    except NeedsReconnect:
        return None, EmailError.GOOGLE_NOT_CONNECTED
    except TransientError:
        return None, EmailError.GOOGLE_UNAVAILABLE
    except CallFailed as exc:
        no_scope = exc.kind == "missing_scope"
        return None, EmailError.NO_GMAIL_PERMISSION if no_scope else EmailError.GOOGLE_UNAVAILABLE


def _call_gmail(
    calls: Calls, access: str, raw: bytes
) -> tuple[EmailState, EmailError | None, str | None]:
    """Once. Only a connection that never opened proves that nothing was sent."""
    text = base64.urlsafe_b64encode(raw).decode()
    try:
        message_id = calls.do("gmail.send", lambda: calls.google.send_mail(access, text))
    except TransientError:
        return EmailState.UNKNOWN, EmailError.NO_ANSWER, None
    except CallFailed as exc:
        if exc.kind == "never_connected":
            return EmailState.FAILED, EmailError.NO_CONNECTION, None
        off = exc.kind == "api_disabled"
        error = EmailError.GMAIL_API_DISABLED if off else EmailError.REFUSED_BY_GOOGLE
        return EmailState.UNKNOWN, error, None
    return EmailState.SENT, None, message_id


def give_up(db: Session, job: ClaimedJob, reason: str) -> None:
    """The worker died, or something unexpected happened."""
    row = _ours(db, job)
    if row is None:
        return
    if row.state == EmailState.SENDING:
        _end(db, row, EmailState.UNKNOWN, EmailError.WORKER_STOPPED)
    else:
        _end(db, row, EmailState.FAILED, EmailError.GOOGLE_UNAVAILABLE)
