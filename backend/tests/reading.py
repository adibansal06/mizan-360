"""Made-up AI answers, saved as the worker saves them, but without the PDF and queue steps.

They come from the gold files of D01 to D20. They are never a result of a real AI.
"""

from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Engine
from sqlalchemy.orm import Session

from mizan import worker
from mizan.ai import Ai
from mizan.db import scope_to_org
from mizan.extraction.answer import parse_answer
from mizan.extraction.check import check
from mizan.models import Document, DocumentPage, ExtractionRun, LlmCall
from mizan.records import save_reading
from tests.ai import answered
from tests.gold import gold, page_texts, pages, perfect_answer


def add_read(
    engine: Engine, name: str, org: UUID, answer: dict[str, Any] | None = None, doc_type: str = ""
) -> UUID:
    """A document that was just read. Gives its id. The check of its order is now in the queue."""
    with Session(engine) as db, db.begin():
        scope_to_org(db, org)
        return read_into(db, name, answer, doc_type)


def read_into(
    db: Session, name: str, answer: dict[str, Any] | None = None, doc_type: str = ""
) -> UUID:
    """The same, in the caller's transaction."""
    document = Document(
        doc_type=doc_type or gold(name)["doc_type"], status="processing", sha256=uuid4().hex,
        file_name="x.pdf", byte_size=1, page_count=1,
    )  # fmt: skip
    db.add(document)
    db.flush()
    for n, page in enumerate(page_texts(name), start=1):
        db.add(
            DocumentPage(
                document_id=document.id, page_no=n, text=page.text, words=page.words,
                text_source=page.source, image=b"x",
            )
        )  # fmt: skip
    save_made_up(db, document, name, answer)
    return document.id


def save_made_up(
    db: Session, document: Document, name: str, answer: dict[str, Any] | None = None
) -> None:
    call = LlmCall(
        purpose="extraction", provider="made-up", model="made-up", prompt_version="made-up",
        status="ok", cost_usd=0, is_worst_case=False, price_version="made-up",
    )  # fmt: skip
    db.add(call)
    db.flush()
    text = answered(answer or perfect_answer(name)).text
    run = ExtractionRun(
        document_id=document.id, llm_call_id=call.id, doc_type=document.doc_type, model="made-up",
        prompt_version="made-up", input_hash="made-up", stop_reason="end_turn", answer=text,
    )  # fmt: skip
    db.add(run)
    db.flush()
    reading = check(parse_answer(text, document.doc_type), pages(name), document.doc_type)
    save_reading(db, document, run, reading)


def check_all(engine: Engine) -> None:
    """Does everything in the queue."""
    while worker.run_once(engine, worker.job_types(Ai())):
        pass
