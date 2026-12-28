"""Fills the local database with documents to click through, while there is no AI key.

From backend/, after the seed: uv run python -m tests.local_data

The readings are MADE UP from the gold files of five dev cases, and of two extra ones about vendors
(tests/extra_cases.py). They are not a result of any AI,
and each row says so. Matching is real: the worker does it. This file is outside `src`, so it
isn't in the image.
"""

import hashlib

from sqlalchemy import select
from sqlalchemy.orm import Session

from mizan import pdf
from mizan.config import Settings, get_settings
from mizan.db import make_engine, scope_to_org
from mizan.models import Document, DocumentPage, Org
from mizan.seed import CLIENTS
from mizan.storage import blobs
from tests.extra_cases import DEMO_FILES
from tests.gold import DEV_FILES, gold, pdf_bytes
from tests.reading import save_made_up

CASES = ("D01", "D04", "D05", "D13", "D20")
CLIENT = next(iter(CLIENTS))


def fill(settings: Settings) -> list[str]:
    """Returns the files it added. A file that is already there is left unchanged."""
    if settings.app_env == "demo":
        raise SystemExit("Made-up readings can't be used when APP_ENV=demo")
    engine = make_engine(settings)
    added = []
    try:
        with Session(engine) as db:
            org = db.scalar(select(Org.id).where(Org.name == CLIENT))
        if org is None:
            raise SystemExit("Create the demo users first: uv run python -m mizan.seed")
        for name in [*(name for name in DEV_FILES if name.startswith(CASES)), *DEMO_FILES]:
            with Session(engine) as db, db.begin():  # all of one document, or nothing
                scope_to_org(db, org)
                if _add(db, name):
                    added.append(name)
    finally:
        engine.dispose()
    return added


def _add(db: Session, name: str) -> bool:
    data = pdf_bytes(name)
    sha256 = hashlib.sha256(data).hexdigest()
    if db.scalar(select(Document.id).where(Document.sha256 == sha256)):
        return False
    pages = pdf.read_pages(data)
    document = Document(
        doc_type=gold(name)["doc_type"], status="processing", sha256=sha256, byte_size=len(data),
        file_name=f"made-up reading, {name.replace('/', ' ')}.pdf", page_count=len(pages),
    )  # fmt: skip
    db.add(document)
    db.flush()
    blobs.put(db, document.id, data)
    for page_no, page in enumerate(pages, start=1):
        db.add(
            DocumentPage(
                document_id=document.id, page_no=page_no, text=page.text, words=page.words,
                text_source=page.source,
                image=pdf.page_image(data, page_no),
            )
        )  # fmt: skip
    save_made_up(db, document, name)
    return True


if __name__ == "__main__":
    files = fill(get_settings())
    print("Added, with MADE-UP readings:", ", ".join(files) or "none (they are already there)")
    print("The worker does the matching: uv run python -m mizan.worker")
