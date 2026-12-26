"""The `ingest` job: saves the text and a picture of each page. Part 2 continues with the AI."""

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import func, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from mizan import pdf
from mizan.documents import FailureReason
from mizan.jobs import ClaimedJob, JobFailed
from mizan.models import Document, DocumentPage
from mizan.pdf import UnreadablePdf
from mizan.storage import blobs

MIN_LETTERS = 50  # on one page. A scanner app's stamp has fewer; a real document has hundreds


def has_usable_text(pages: Sequence[str]) -> bool:
    """False for scans, and for fonts that don't turn into letters."""
    for page in pages:
        characters = "".join(page.split())
        readable = sum(c.isalnum() for c in characters)
        if readable >= MIN_LETTERS and readable * 2 >= len(characters):
            return True
    return False


def ingest(db: Session, job: ClaimedJob) -> None:
    """Safe to run twice: a page that is already saved is left alone.

    No transaction stays open while the PDF is read, because that is slow.
    """
    document_id = UUID(job.payload["document_id"])
    db.execute(
        update(Document)
        .where(Document.id == document_id, Document.status == "uploaded")
        .values(status="processing", updated_at=func.now())
    )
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
