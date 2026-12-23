"""Database tables. Every change here needs a migration (a test checks this)."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, Index, Text, func, text
from sqlalchemy.orm import Mapped, mapped_column

from mizan.db import Base


class ErrorEvent(Base):
    """One unexpected failure. Holds no message, because messages can quote document text."""

    __tablename__ = "error_events"
    __table_args__ = (
        CheckConstraint("source IN ('api', 'worker')", name="source"),
        CheckConstraint("category IN ('unhandled', 'database')", name="category"),
        Index(None, "occurred_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=text("gen_random_uuid()"))
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    source: Mapped[str] = mapped_column(Text)
    category: Mapped[str] = mapped_column(Text)
    error_type: Mapped[str] = mapped_column(Text)
    location: Mapped[str | None] = mapped_column(Text)
    route: Mapped[str | None] = mapped_column(Text)
    request_id: Mapped[str | None] = mapped_column(Text)
