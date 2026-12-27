"""The `ingest` job: saves the text and a picture of each page, then has the AI read them."""

from uuid import UUID

from sqlalchemy import Engine, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, undefer

from mizan import jobs, pdf
from mizan.ai import Ai
from mizan.documents import FailureReason
from mizan.external import CallFailed
from mizan.extraction.check import check
from mizan.extraction.evidence import Page
from mizan.extraction.read import PageInput, Reader, SchemaFailed
from mizan.jobs import ClaimedJob, JobFailed
from mizan.llm_calls import BudgetExceeded, DbLedger
from mizan.models import Document, DocumentPage
from mizan.pdf import UnreadablePdf, has_usable_text
from mizan.records import current_run, save_reading
from mizan.storage import blobs


def ingest(db: Session, job: ClaimedJob, ai: Ai) -> None:
    """Safe to run twice: pages, and answers of the AI, that are already saved are used again.

    No transaction stays open while the PDF is read or the AI answers, because both are slow.
    """
    document_id = UUID(job.payload["document_id"])
    db.execute(
        update(Document)
        .where(Document.id == document_id, Document.status == "uploaded")
        .values(status="processing", updated_at=func.now())
    )
    db.commit()
    _save_pages(db, document_id)
    _read(db, job, document_id, ai)


def _save_pages(db: Session, document_id: UUID) -> None:
    saved = select(func.count()).where(DocumentPage.document_id == document_id)
    expected = select(Document.page_count).where(Document.id == document_id)
    if db.scalar(saved) == db.scalar(expected):
        db.commit()
        return
    data = blobs.get(db, document_id)
    db.commit()

    try:
        pages = pdf.read_pages(data)
        if not has_usable_text([page.text for page in pages]):
            raise JobFailed(FailureReason.NO_TEXT_LAYER)
        for page_no, page in enumerate(pages, start=1):
            image = pdf.page_image(data, page_no)
            db.execute(
                insert(DocumentPage)
                .values(
                    document_id=document_id,
                    page_no=page_no,
                    text=page.text,
                    words=page.words,
                    image=image,
                )
                .on_conflict_do_nothing(index_elements=["org_id", "document_id", "page_no"])
            )
            db.commit()
    except UnreadablePdf:
        raise JobFailed(FailureReason.DAMAGED_FILE) from None


def _read(db: Session, job: ClaimedJob, document_id: UUID, ai: Ai) -> None:
    if ai.provider is None or ai.model is None:
        raise JobFailed(FailureReason.AI_NOT_CONFIGURED)
    doc_type = db.scalars(select(Document.doc_type).where(Document.id == document_id)).one()
    saved = db.scalars(
        select(DocumentPage)
        .where(DocumentPage.document_id == document_id)
        .order_by(DocumentPage.page_no)
        .options(undefer(DocumentPage.image))
    ).all()
    inputs = [PageInput(page.text, page.image) for page in saved]
    pages = [Page(page.text, page.words, readable=has_usable_text([page.text])) for page in saved]
    db.commit()

    engine = db.get_bind()
    assert isinstance(engine, Engine)  # noqa: S101 - narrows the type for mypy
    ledger = DbLedger(engine, job, document_id, doc_type, ai)
    try:
        answer = Reader(ai, ledger).read(doc_type, inputs)
    except BudgetExceeded:
        raise JobFailed(FailureReason.BUDGET_EXCEEDED) from None
    except SchemaFailed:
        raise JobFailed(FailureReason.SCHEMA) from None
    except CallFailed as exc:
        if exc.kind == "not_authorised":
            raise JobFailed(FailureReason.AI_NOT_CONFIGURED) from None
        if exc.kind == "daily_limit":  # the queue would give up long before it ends
            raise JobFailed(FailureReason.AI_UNAVAILABLE) from None
        raise
    reading = check(answer, pages, doc_type)

    jobs.hold(db, job)
    document = db.get_one(Document, document_id)
    run = current_run(db, document)
    assert run is not None  # noqa: S101 - just saved
    save_reading(db, document, run, reading)
