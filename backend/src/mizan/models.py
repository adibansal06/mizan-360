"""Database tables. Every change here needs a migration (a test checks this)."""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    LargeBinary,
    Text,
    UniqueConstraint,
    func,
    text,
    true,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from mizan.db import Base
from mizan.migrations.isolation import CURRENT_ORG


def _id() -> Mapped[UUID]:
    return mapped_column(primary_key=True, server_default=text("gen_random_uuid()"))


def _now() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now())


def _org() -> Mapped[UUID]:
    """The client a row belongs to. Postgres fills in the session's client (mizan.db)."""
    return mapped_column(ForeignKey("orgs.id"), server_default=text(CURRENT_ORG))


class Org(Base):
    """A client: one customer company. Its rows are hidden from every other client."""

    __tablename__ = "orgs"

    id: Mapped[UUID] = _id()
    name: Mapped[str] = mapped_column(Text, unique=True)
    created_at: Mapped[datetime] = _now()


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("role IN ('clerk', 'manager', 'admin')", name="role"),
        CheckConstraint("username = lower(username)", name="username_lowercase"),
        UniqueConstraint("org_id", "id"),  # lets other tables link to a user of the same client
    )

    id: Mapped[UUID] = _id()
    org_id: Mapped[UUID] = mapped_column(ForeignKey("orgs.id"))
    username: Mapped[str] = mapped_column(Text, unique=True)
    display_name: Mapped[str] = mapped_column(Text)
    role: Mapped[str] = mapped_column(Text)
    password_hash: Mapped[str] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(server_default=true())
    created_at: Mapped[datetime] = _now()


class UserSession(Base):
    """A login. Holds only a hash of the token that the browser keeps in its cookie."""

    __tablename__ = "sessions"

    id: Mapped[UUID] = _id()
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    token_hash: Mapped[str] = mapped_column(Text, unique=True)
    created_at: Mapped[datetime] = _now()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class LoginAttempt(Base):
    """One failed login. The username and address are stored only as keyed hashes, because
    people sometimes type their password into the username box."""

    __tablename__ = "login_attempts"
    __table_args__ = (
        Index(None, "username_key", "attempted_at"),
        Index(None, "address_key", "attempted_at"),
    )

    id: Mapped[UUID] = _id()
    username_key: Mapped[str] = mapped_column(Text)
    address_key: Mapped[str] = mapped_column(Text)
    attempted_at: Mapped[datetime] = _now()


class AuditEvent(Base):
    """One material action. Append-only: the app's database role can't change or delete rows.

    Add rows with mizan.audit.record(). db.add() would fail when no client is set.
    """

    __tablename__ = "audit_events"
    __table_args__ = (
        ForeignKeyConstraint(["org_id", "actor_user_id"], ["users.org_id", "users.id"]),
        CheckConstraint("actor_user_id IS NULL OR org_id IS NOT NULL", name="actor_has_org"),
        Index(None, "entity_type", "entity_id"),
    )

    id: Mapped[UUID] = _id()
    created_at: Mapped[datetime] = _now()
    org_id: Mapped[UUID | None] = mapped_column(ForeignKey("orgs.id"))
    actor_user_id: Mapped[UUID | None]
    action: Mapped[str] = mapped_column(Text)
    entity_type: Mapped[str] = mapped_column(Text)
    entity_id: Mapped[UUID | None]
    before: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    after: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    request_id: Mapped[str | None] = mapped_column(Text)


class ErrorEvent(Base):
    """One unexpected failure. Holds no message, because messages can quote document text.

    Add rows with insert(...).inline(). db.add() would fail when no client is set.
    """

    __tablename__ = "error_events"
    __table_args__ = (
        CheckConstraint("source IN ('api', 'worker')", name="source"),
        CheckConstraint("category IN ('unhandled', 'database')", name="category"),
        Index(None, "occurred_at"),
    )

    id: Mapped[UUID] = _id()
    occurred_at: Mapped[datetime] = _now()
    org_id: Mapped[UUID | None] = mapped_column(ForeignKey("orgs.id"))
    source: Mapped[str] = mapped_column(Text)
    category: Mapped[str] = mapped_column(Text)
    error_type: Mapped[str] = mapped_column(Text)
    location: Mapped[str | None] = mapped_column(Text)
    route: Mapped[str | None] = mapped_column(Text)
    request_id: Mapped[str | None] = mapped_column(Text)


class Job(Base):
    """Work for the worker process (see mizan.jobs). The payload holds IDs, never document text."""

    __tablename__ = "jobs"
    __table_args__ = (
        CheckConstraint("status IN ('queued', 'running', 'done', 'failed')", name="status"),
        UniqueConstraint("org_id", "idempotency_key"),
    )

    id: Mapped[UUID] = _id()
    org_id: Mapped[UUID] = mapped_column(ForeignKey("orgs.id"))
    type: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    idempotency_key: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default="queued")
    attempts: Mapped[int] = mapped_column(server_default="0")
    max_attempts: Mapped[int] = mapped_column(server_default="5")
    run_after: Mapped[datetime] = _now()
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # An exception type or a fixed message of ours, never an exception's own text.
    last_error: Mapped[str | None] = mapped_column(Text)
    correlation_id: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now()


class Document(Base):
    """One uploaded file. A client's copy of a file is never linked to another client's."""

    __tablename__ = "documents"
    __table_args__ = (
        CheckConstraint(
            "doc_type IN ('invoice', 'purchase_order', 'goods_receipt', 'credit_note', 'policy',"
            " 'other')",
            name="doc_type",
        ),
        CheckConstraint(
            "status IN ('uploaded', 'processing', 'extracted', 'needs_review', 'verified',"
            " 'failed')",
            name="status",
        ),
        CheckConstraint(
            "(status = 'failed') = (failure_reason IS NOT NULL)", name="failed_has_reason"
        ),
        UniqueConstraint("org_id", "id"),
        UniqueConstraint("org_id", "sha256"),
        Index(None, "org_id", "created_at", "id"),
    )

    id: Mapped[UUID] = _id()
    org_id: Mapped[UUID] = _org()
    doc_type: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default="uploaded")
    failure_reason: Mapped[str | None] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(Text)
    file_name: Mapped[str] = mapped_column(Text)  # the uploader's label, never a path
    byte_size: Mapped[int]
    page_count: Mapped[int]
    document_number: Mapped[str | None] = mapped_column(Text)
    vendor_name: Mapped[str | None] = mapped_column(Text)  # as printed on the document
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now()


class DocumentBlob(Base):
    """The original file. Read and written only through mizan.storage."""

    __tablename__ = "document_blobs"
    __table_args__ = (
        ForeignKeyConstraint(["org_id", "document_id"], ["documents.org_id", "documents.id"]),
        UniqueConstraint("org_id", "id"),
        UniqueConstraint("org_id", "document_id"),
    )

    id: Mapped[UUID] = _id()
    org_id: Mapped[UUID] = _org()
    document_id: Mapped[UUID]
    content: Mapped[bytes] = mapped_column(LargeBinary)


class DocumentPage(Base):
    """One page: its text, its words with their positions (mizan.pdf.PageText), and a PNG of it."""

    __tablename__ = "document_pages"
    __table_args__ = (
        ForeignKeyConstraint(["org_id", "document_id"], ["documents.org_id", "documents.id"]),
        CheckConstraint("page_no >= 1", name="page_no"),
        UniqueConstraint("org_id", "id"),
        UniqueConstraint("org_id", "document_id", "page_no"),
    )

    id: Mapped[UUID] = _id()
    org_id: Mapped[UUID] = _org()
    document_id: Mapped[UUID]
    page_no: Mapped[int]  # the first page is 1
    text: Mapped[str] = mapped_column(Text)
    words: Mapped[list[Any]] = mapped_column(JSONB)
    image: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)  # large: load it when needed
