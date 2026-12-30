"""The `ingest` job: saves the text and a picture of each page, then has the AI read them."""

from datetime import timedelta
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
from mizan.extraction.read import Reader, SchemaFailed, page_input
from mizan.jobs import ClaimedJob, JobFailed
from mizan.llm_calls import BudgetExceeded, DbLedger
from mizan.models import Document, DocumentPage
from mizan.pdf import OcrFailed, PageText, UnreadablePdf, has_usable_text
from mizan.records import current_run, save_reading
from mizan.storage import blobs

# Renewed before every page. So it has to be longer than 30 s to open the file, one page with OCR
# (40 s, mizan.pdf), and two calls to the AI of 65 s (mizan.llm), plus saving.
LEASE = timedelta(minutes=10)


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
    _save_pages(db, job, document_id)
    _check_readable(db, document_id)
    _read(db, job, document_id, ai)


def _save_pages(db: Session, job: ClaimedJob, document_id: UUID) -> None:
    """Pages that are already saved are skipped, because OCR is slow."""
    saved = set(
        db.scalars(select(DocumentPage.page_no).where(DocumentPage.document_id == document_id))
    )
    expected = db.scalars(select(Document.page_count).where(Document.id == document_id)).one()
    if len(saved) == expected:
        db.commit()
        return
    data = blobs.get(db, document_id)
    db.commit()

    try:
        for page_no, page in enumerate(pdf.read_pages(data), start=1):
            if page_no in saved:
                continue
            jobs.renew(db, job, LEASE)
            db.commit()
            is_scan = not has_usable_text([page.text])
            if is_scan:
                page = pdf.read_scan(data, page_no) or page
            image = pdf.page_image(data, page_no, "jpeg" if is_scan else "png", page.turned)
            db.execute(
                insert(DocumentPage)
                .values(
                    document_id=document_id,
                    page_no=page_no,
                    text=page.text,
                    text_source=page.source,
                    turned=page.turned,
                    words=page.words,
                    image=image,
                )
                .on_conflict_do_nothing(index_elements=["org_id", "document_id", "page_no"])
            )
            db.commit()
    except OcrFailed:
        raise JobFailed(FailureReason.SCAN_FAILED) from None
    except UnreadablePdf:
        raise JobFailed(FailureReason.DAMAGED_FILE) from None


def _check_readable(db: Session, document_id: UUID) -> None:
    texts = db.scalars(select(DocumentPage.text).where(DocumentPage.document_id == document_id))
    readable = has_usable_text(list(texts))
    db.commit()
    if not readable:
        raise JobFailed(FailureReason.UNREADABLE_SCAN)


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
    inputs = [
        page_input(
            PageText(page.text, page.words, "ocr" if page.text_source == "ocr" else "file"),
            page.image,
        )
        for page in saved
    ]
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
