"""Where original files are kept (ADR-012): in Postgres today, behind a small interface."""

from typing import Protocol
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from mizan.models import DocumentBlob


class BlobStore(Protocol):
    def put(self, db: Session, document_id: UUID, content: bytes) -> None: ...

    def get(self, db: Session, document_id: UUID) -> bytes: ...


class PostgresBlobStore:
    """Files are saved in the caller's transaction, so a document never exists without its file."""

    def put(self, db: Session, document_id: UUID, content: bytes) -> None:
        db.add(DocumentBlob(document_id=document_id, content=content))
        db.flush()

    def get(self, db: Session, document_id: UUID) -> bytes:
        found = select(DocumentBlob.content).where(DocumentBlob.document_id == document_id)
        return db.scalars(found).one()


blobs: BlobStore = PostgresBlobStore()
