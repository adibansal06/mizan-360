"""The job that has an email's text written. It always ends with a draft: if the AI can't, it is our
own text."""

from datetime import timedelta
from uuid import UUID

import structlog
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from mizan import jobs
from mizan.ai import Ai
from mizan.emails import write
from mizan.emails.facts import About
from mizan.emails.states import EmailState, Request, TemplateBecause
from mizan.jobs import ClaimedJob
from mizan.llm_calls import CallLedger
from mizan.models import EmailMessage, Invoice

log = structlog.get_logger(__name__)

JOB = "email_draft"
LEASE = timedelta(minutes=5)  # two calls to the AI


def queue(db: Session, email: EmailMessage) -> None:
    """In the caller's transaction, after the email's version has gone up."""
    payload = {"email_id": str(email.id), "version": email.version}
    key = f"{JOB}:{email.id}:{email.version}"
    jobs.enqueue(db, JOB, payload, org_id=email.org_id, key=key)


def _email(db: Session, job: ClaimedJob) -> EmailMessage | None:
    """Null: it was written already."""
    row = db.scalars(
        select(EmailMessage).where(EmailMessage.id == UUID(job.payload["email_id"]))
    ).one()
    is_ours = row.state == EmailState.WRITING and row.version == job.payload["version"]
    return row if is_ours else None


def draft(db: Session, job: ClaimedJob, *, ai: Ai) -> None:
    row = _email(db, job)
    if row is None:
        return
    about, request = About.model_validate(row.about), Request(row.request)
    document_id = db.scalars(select(Invoice.document_id).where(Invoice.id == row.invoice_id)).one()
    engine = db.get_bind()
    assert isinstance(engine, Engine)  # noqa: S101 - narrows the type for mypy
    db.commit()  # nothing stays open while the AI writes
    version = write.prompt_version()
    ledger = CallLedger(engine, job.org_id, document_id, ai, write.PURPOSE, version)
    written = write.write(ai, ledger, about, request)
    jobs.hold(db, job)
    _save(row, written, ai.model, version)
    # Only the kinds of problems: the rest of each one quotes the text.
    refused = [[why.partition(":")[0] for why in each] for each in written.refused]
    log.info("email_drafted", template_because=written.template_because, refused=refused)


def _save(row: EmailMessage, written: write.Written, model: str | None, version: str) -> None:
    row.text, row.state = written.text, EmailState.DRAFT
    row.template_because = written.template_because
    is_ai = written.template_because is None
    row.written_by = "ai" if is_ai else "template"
    row.model, row.prompt_version = (model, version) if is_ai else (None, None)
    row.version += 1


def give_up(db: Session, job: ClaimedJob, reason: str) -> None:
    """The worker died, or something unexpected happened. There is a draft all the same."""
    if row := _email(db, job):
        text = write.template(About.model_validate(row.about), Request(row.request))
        ours = write.Written(text, TemplateBecause.AI_UNAVAILABLE)
        _save(row, ours, None, write.prompt_version())
        db.flush()
