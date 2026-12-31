"""Database tables. Every change here needs a migration (a test checks this)."""

from collections.abc import Sequence
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Computed,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    LargeBinary,
    Numeric,
    Text,
    UniqueConstraint,
    false,
    func,
    text,
    true,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.dialects.postgresql.base import ischema_names
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import UserDefinedType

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
        CheckConstraint(
            "detected_type IN ('invoice', 'purchase_order', 'goods_receipt', 'credit_note',"
            " 'other')",
            name="detected_type",
        ),
        CheckConstraint("(type_chosen_by IS NULL) = (type_chosen_at IS NULL)", name="type_chosen"),
        CheckConstraint("vendor_linked_via IN ('gstin', 'person')", name="vendor_linked_via"),
        CheckConstraint(
            "num_nonnulls(vendor_id, vendor_linked_via, vendor_linked_at) IN (0, 3)",
            name="vendor_link_complete",
        ),
        CheckConstraint(
            "(vendor_linked_by IS NOT NULL) = (vendor_linked_via IS NOT DISTINCT FROM 'person')",
            name="vendor_linked_by_a_person",
        ),
        ForeignKeyConstraint(["org_id", "type_chosen_by"], ["users.org_id", "users.id"]),
        ForeignKeyConstraint(["org_id", "vendor_linked_by"], ["users.org_id", "users.id"]),
        ForeignKeyConstraint(["org_id", "vendor_id"], ["vendors.org_id", "vendors.id"]),
        UniqueConstraint("org_id", "id"),
        UniqueConstraint("org_id", "sha256"),
        Index(None, "org_id", "vendor_id"),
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
    detected_type: Mapped[str | None] = mapped_column(Text)  # what the AI thinks it is
    type_chosen_by: Mapped[UUID | None]  # the person who settled a difference
    type_chosen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    vendor_id: Mapped[UUID | None]  # the vendor it is linked to (mizan.vendors)
    vendor_linked_via: Mapped[str | None] = mapped_column(Text)
    vendor_linked_by: Mapped[UUID | None]  # only if a person did it
    vendor_linked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    vendor_link_reason: Mapped[str | None] = mapped_column(Text)
    # Goes up when it is read, its type is chosen, a value is corrected or its vendor changes.
    version: Mapped[int] = mapped_column(server_default="1")
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now()

    @property
    def type_mismatch(self) -> bool:
        """The AI sees another type than the uploader chose, and nobody has settled it yet."""
        return self.detected_type not in (None, self.doc_type) and self.type_chosen_at is None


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
    """One page: its text, its words with their positions (mizan.pdf.PageText), and its
    picture: a PNG, or a JPEG if the page has no text of its own."""

    __tablename__ = "document_pages"
    __table_args__ = (
        ForeignKeyConstraint(["org_id", "document_id"], ["documents.org_id", "documents.id"]),
        CheckConstraint("page_no >= 1", name="page_no"),
        CheckConstraint("text_source IN ('file', 'ocr')", name="text_source"),
        CheckConstraint("turned IN (0, 90, 180, 270)", name="turned"),
        UniqueConstraint("org_id", "id"),
        UniqueConstraint("org_id", "document_id", "page_no"),
    )

    id: Mapped[UUID] = _id()
    org_id: Mapped[UUID] = _org()
    document_id: Mapped[UUID]
    page_no: Mapped[int]  # the first page is 1
    text: Mapped[str] = mapped_column(Text)
    words: Mapped[list[Any]] = mapped_column(JSONB)
    # `ocr`: read from the picture of a scan. It can be wrong, and the AI must never get it.
    text_source: Mapped[str] = mapped_column(Text)
    # Degrees clockwise that Mizan turned a scan to read it. `words` and `image` are turned already.
    turned: Mapped[int] = mapped_column(server_default="0")
    image: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)  # large: load it when needed


# ---- Read with AI ----


def _link(column: str, table: str) -> ForeignKeyConstraint:
    return ForeignKeyConstraint(["org_id", column], [f"{table}.org_id", f"{table}.id"])


class BlankPage(Base):
    """A Finance Manager has seen the picture of this page, and says that nothing is on it. Never
    changed or deleted."""

    __tablename__ = "blank_pages"
    __table_args__ = (
        ForeignKeyConstraint(
            ["org_id", "document_id", "page_no"],
            ["document_pages.org_id", "document_pages.document_id", "document_pages.page_no"],
            name="fk_blank_pages_page",
        ),
        _link("marked_by", "users"),
        UniqueConstraint("org_id", "id"),
        UniqueConstraint("org_id", "document_id", "page_no"),
    )

    id: Mapped[UUID] = _id()
    org_id: Mapped[UUID] = _org()
    document_id: Mapped[UUID]
    page_no: Mapped[int]
    marked_by: Mapped[UUID]
    created_at: Mapped[datetime] = _now()


def _text() -> Mapped[str | None]:
    return mapped_column(Text)


def _number() -> Mapped[Decimal | None]:
    """No fixed number of decimals, so a printed amount is never rounded by the database."""
    return mapped_column(Numeric)


class LlmCall(Base):
    """One attempt at asking the AI. Saved before the call with its highest possible cost, then
    updated. Never holds the question or the answer. About a document, a question to Ask Mizan, or
    neither."""

    __tablename__ = "llm_calls"
    __table_args__ = (
        _link("document_id", "documents"),
        _link("question_id", "ask_questions"),
        CheckConstraint("cost_usd >= 0", name="cost_usd"),
        UniqueConstraint("org_id", "id"),
        Index(None, "org_id", "created_at"),
        Index(None, "org_id", "document_id"),
        Index(None, "org_id", "question_id"),
    )

    id: Mapped[UUID] = _id()
    org_id: Mapped[UUID] = _org()
    document_id: Mapped[UUID | None]
    question_id: Mapped[UUID | None]
    purpose: Mapped[str] = mapped_column(Text)
    provider: Mapped[str] = mapped_column(Text)
    model: Mapped[str] = mapped_column(Text)
    prompt_version: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)  # started, ok, or what went wrong (mizan.external)
    input_tokens: Mapped[int | None]
    output_tokens: Mapped[int | None]
    cached_tokens: Mapped[int | None]  # of the input. Null: the provider didn't say
    cost_usd: Mapped[Decimal] = mapped_column(Numeric)
    is_worst_case: Mapped[bool]  # no answer arrived, but it may have been billed
    price_version: Mapped[str] = mapped_column(Text)
    latency_ms: Mapped[int | None]
    request_id: Mapped[str | None] = _text()
    created_at: Mapped[datetime] = _now()


class ExtractionRun(Base):
    """One answer of the AI about one document, exactly as it came. Never changed."""

    __tablename__ = "extraction_runs"
    __table_args__ = (
        _link("document_id", "documents"),
        _link("llm_call_id", "llm_calls"),
        UniqueConstraint("org_id", "id"),
        UniqueConstraint("org_id", "llm_call_id"),
        Index(None, "org_id", "document_id", "created_at"),
    )

    id: Mapped[UUID] = _id()
    org_id: Mapped[UUID] = _org()
    document_id: Mapped[UUID]
    llm_call_id: Mapped[UUID]
    doc_type: Mapped[str] = mapped_column(Text)  # the type we asked about
    model: Mapped[str] = mapped_column(Text)
    prompt_version: Mapped[str] = mapped_column(Text)
    input_hash: Mapped[str] = mapped_column(Text)  # the same question gives the same hash
    stop_reason: Mapped[str] = mapped_column(Text)
    answer: Mapped[str] = mapped_column(Text)
    problems: Mapped[list[str] | None] = mapped_column(JSONB(none_as_null=True))  # null: usable
    created_at: Mapped[datetime] = _now()


class ExtractedField(Base):
    """One value outside a table: what the AI read, and what our checks say about it."""

    __tablename__ = "extracted_fields"
    __table_args__ = (
        _link("run_id", "extraction_runs"),
        CheckConstraint(
            "confidence IN ('verified', 'plausible', 'low', 'missing')", name="confidence"
        ),
        UniqueConstraint("org_id", "id"),
        UniqueConstraint("org_id", "run_id", "name"),
    )

    id: Mapped[UUID] = _id()
    org_id: Mapped[UUID] = _org()
    run_id: Mapped[UUID]
    name: Mapped[str] = mapped_column(Text)
    raw_text: Mapped[str | None] = _text()
    value: Mapped[str | None] = _text()
    page_no: Mapped[int | None]
    evidence: Mapped[str | None] = _text()
    confidence: Mapped[str] = mapped_column(Text)
    problem: Mapped[str | None] = _text()  # why it isn't verified, or why it is missing
    needs_check: Mapped[bool]


class ExtractedLine(Base):
    """One table row, or one other charge. `cells`: name -> raw_text, value, confidence, problem,
    needs_check. Values are strings, never JSON numbers."""

    __tablename__ = "extracted_lines"
    __table_args__ = (
        _link("run_id", "extraction_runs"),
        CheckConstraint("kind IN ('line', 'charge')", name="kind"),
        UniqueConstraint("org_id", "id"),
        UniqueConstraint("org_id", "run_id", "kind", "position"),
    )

    id: Mapped[UUID] = _id()
    org_id: Mapped[UUID] = _org()
    run_id: Mapped[UUID]
    kind: Mapped[str] = mapped_column(Text)
    position: Mapped[int]  # the first is 1
    page_no: Mapped[int]
    evidence: Mapped[str] = mapped_column(Text)
    cells: Mapped[dict[str, dict[str, Any]]] = mapped_column(JSONB)


class FieldCorrection(Base):
    """What a person said about one value that was read. Never changed: the next one, with a higher
    `document_version`, counts instead (mizan.records.values_of)."""

    __tablename__ = "field_corrections"
    __table_args__ = (
        _link("document_id", "documents"),
        _link("run_id", "extraction_runs"),
        _link("extracted_line_id", "extracted_lines"),
        _link("corrected_by", "users"),
        CheckConstraint("action IN ('confirm', 'correct', 'not_printed')", name="action"),
        CheckConstraint(
            "(action = 'not_printed') = (new_value IS NULL)"
            " AND (action = 'not_printed') = (found_on_page IS NULL)",
            name="new_value",
        ),
        CheckConstraint(
            "action <> 'confirm' OR new_value IS NOT DISTINCT FROM old_value", name="confirm"
        ),
        CheckConstraint(
            "action <> 'not_printed' OR extracted_line_id IS NULL", name="not_printed"
        ),
        CheckConstraint(
            "CASE WHEN new_value IS DISTINCT FROM old_value THEN btrim(coalesce(reason, '')) <> ''"
            " ELSE true END",
            name="reason",
        ),
        UniqueConstraint("org_id", "id"),
        UniqueConstraint(
            "org_id", "run_id", "extracted_line_id", "name", "document_version",
            name="uq_field_corrections_one_per_version", postgresql_nulls_not_distinct=True,
        ),
        Index(None, "org_id", "document_id"),
    )  # fmt: skip

    id: Mapped[UUID] = _id()
    org_id: Mapped[UUID] = _org()
    document_id: Mapped[UUID]
    run_id: Mapped[UUID]  # the reading that it is about
    extracted_line_id: Mapped[UUID | None]  # null: a field outside the tables
    name: Mapped[str] = mapped_column(Text)
    action: Mapped[str] = mapped_column(Text)
    old_value: Mapped[str | None] = _text()  # the value in use until then
    new_value: Mapped[str | None] = _text()
    found_on_page: Mapped[bool | None]  # is the new value in the text of the document?
    reason: Mapped[str | None] = _text()
    corrected_by: Mapped[UUID]
    document_version: Mapped[int]  # that this correction made
    created_at: Mapped[datetime] = _now()


# ---- Orders, receipts and invoices, filled from what was read (mizan.records) ----


class _Record:
    """One per document. A value that couldn't be read is null."""

    id: Mapped[UUID] = _id()
    org_id: Mapped[UUID] = _org()
    document_id: Mapped[UUID]
    run_id: Mapped[UUID]
    document_number: Mapped[str | None] = _text()
    document_date: Mapped[date | None]
    vendor_name: Mapped[str | None] = _text()
    vendor_gstin: Mapped[str | None] = _text()
    created_at: Mapped[datetime] = _now()


class _Totals:
    buyer_name: Mapped[str | None] = _text()
    buyer_gstin: Mapped[str | None] = _text()
    currency: Mapped[str | None] = _text()
    subtotal: Mapped[Decimal | None] = _number()
    discount: Mapped[Decimal | None] = _number()
    tax_total: Mapped[Decimal | None] = _number()
    grand_total: Mapped[Decimal | None] = _number()


class _Line:
    id: Mapped[UUID] = _id()
    org_id: Mapped[UUID] = _org()
    extracted_line_id: Mapped[UUID]  # says which cells are verified
    position: Mapped[int]
    line_no: Mapped[str | None] = _text()  # as printed. On an invoice, never a PO line number
    item_code: Mapped[str | None] = _text()
    description: Mapped[str | None] = _text()
    unit: Mapped[str | None] = _text()


class _Priced:
    hsn_sac: Mapped[str | None] = _text()
    qty: Mapped[Decimal | None] = _number()
    unit_price: Mapped[Decimal | None] = _number()
    discount: Mapped[Decimal | None] = _number()
    tax_rate: Mapped[Decimal | None] = _number()
    amount: Mapped[Decimal | None] = _number()


def _record_rules() -> tuple[ForeignKeyConstraint | UniqueConstraint, ...]:
    return (
        _link("document_id", "documents"),
        _link("run_id", "extraction_runs"),
        UniqueConstraint("org_id", "id"),
        UniqueConstraint("org_id", "document_id"),
    )


def _line_rules(parent: str, table: str) -> tuple[ForeignKeyConstraint | UniqueConstraint, ...]:
    return (
        _link(parent, table),
        _link("extracted_line_id", "extracted_lines"),
        UniqueConstraint("org_id", "id"),
        UniqueConstraint("org_id", "extracted_line_id"),
    )


class PurchaseOrder(_Record, _Totals, Base):
    """The number isn't unique: if two orders share one, a person decides."""

    __tablename__ = "purchase_orders"
    __table_args__ = (*_record_rules(), Index(None, "org_id", "document_number"))


class PoLine(_Line, _Priced, Base):
    __tablename__ = "po_lines"
    __table_args__ = (
        *_line_rules("purchase_order_id", "purchase_orders"),
        Index(None, "org_id", "purchase_order_id"),
    )

    purchase_order_id: Mapped[UUID]
    receipt_required: Mapped[bool | None]  # goods: yes, service: no, null: the order doesn't say


class GoodsReceipt(_Record, Base):
    __tablename__ = "goods_receipts"
    __table_args__ = (*_record_rules(), Index(None, "org_id", "po_reference"))

    po_reference: Mapped[str | None] = _text()


class GrnLine(_Line, Base):
    __tablename__ = "grn_lines"
    __table_args__ = (
        *_line_rules("goods_receipt_id", "goods_receipts"),
        Index(None, "org_id", "goods_receipt_id"),
    )

    goods_receipt_id: Mapped[UUID]
    received_qty: Mapped[Decimal | None] = _number()
    rejected_qty: Mapped[Decimal | None] = _number()
    accepted_qty: Mapped[Decimal | None] = _number()


class Invoice(_Record, _Totals, Base):
    __tablename__ = "invoices"
    __table_args__ = (*_record_rules(), Index(None, "org_id", "po_reference"))

    due_date: Mapped[date | None]
    po_reference: Mapped[str | None] = _text()
    place_of_supply: Mapped[str | None] = _text()  # the GST state code
    cgst_rate: Mapped[Decimal | None] = _number()
    cgst: Mapped[Decimal | None] = _number()
    sgst_rate: Mapped[Decimal | None] = _number()
    sgst: Mapped[Decimal | None] = _number()
    igst_rate: Mapped[Decimal | None] = _number()
    igst: Mapped[Decimal | None] = _number()
    round_off: Mapped[Decimal | None] = _number()


class InvoiceLine(_Line, _Priced, Base):
    __tablename__ = "invoice_lines"
    __table_args__ = (
        *_line_rules("invoice_id", "invoices"),
        CheckConstraint(
            "line_kind IN ('item', 'freight', 'packing', 'other_charge', 'discount', 'round_off')",
            name="line_kind",
        ),
        Index(None, "org_id", "invoice_id"),
    )

    invoice_id: Mapped[UUID]
    line_kind: Mapped[str] = mapped_column(Text)


# ---- Vendors (mizan.vendors) ----


class Vendor(Base):
    """A company that sends invoices. Unverified until a Finance Manager confirms it."""

    __tablename__ = "vendors"
    __table_args__ = (
        _link("confirmed_by", "users"),
        CheckConstraint("status IN ('unverified', 'confirmed')", name="status"),
        CheckConstraint(
            "num_nonnulls(confirmed_by, confirmed_at) ="
            " CASE status WHEN 'confirmed' THEN 2 ELSE 0 END",
            name="confirmed_by_a_person",
        ),
        UniqueConstraint("org_id", "id"),
    )

    id: Mapped[UUID] = _id()
    org_id: Mapped[UUID] = _org()
    name: Mapped[str | None] = _text()  # as first printed; null if it couldn't be read
    status: Mapped[str] = mapped_column(Text, server_default="unverified")
    confirmed_by: Mapped[UUID | None]
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    confirm_reason: Mapped[str | None] = _text()
    created_at: Mapped[datetime] = _now()


class VendorIdentifier(Base):
    """What proves who a vendor is. One GSTIN or PAN never belongs to two vendors of a client."""

    __tablename__ = "vendor_identifiers"
    __table_args__ = (
        _link("vendor_id", "vendors"),
        CheckConstraint("kind IN ('gstin', 'pan')", name="kind"),
        UniqueConstraint("org_id", "id"),
        UniqueConstraint("org_id", "kind", "value"),
        Index(None, "org_id", "vendor_id"),
    )

    id: Mapped[UUID] = _id()
    org_id: Mapped[UUID] = _org()
    vendor_id: Mapped[UUID]
    kind: Mapped[str] = mapped_column(Text)
    value: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()


class VendorAlias(Base):
    """A name printed on a document that carries the vendor's GSTIN. Only a hint, never proof."""

    __tablename__ = "vendor_aliases"
    __table_args__ = (
        _link("vendor_id", "vendors"),
        UniqueConstraint("org_id", "id"),
        UniqueConstraint("org_id", "vendor_id", "name_key"),
    )

    id: Mapped[UUID] = _id()
    org_id: Mapped[UUID] = _org()
    vendor_id: Mapped[UUID]
    name: Mapped[str] = mapped_column(Text)
    name_key: Mapped[str] = mapped_column(Text)  # mizan.vendors.name_key()
    created_at: Mapped[datetime] = _now()


# ---- Matching (mizan.reconciliation) ----

_OUTCOMES = (
    "('MATCHED', 'MATCHED_WITHIN_TOLERANCE', 'NEEDS_REVIEW', 'INCOMPLETE', 'MISMATCH', 'HOLD')"
)


def _json() -> Mapped[dict[str, Any]]:
    return mapped_column(JSONB)


class RuleConfigVersion(Base):
    """One version of a client's policy (mizan.policy_config). Never changed; the highest version
    is in use. Only the first has no human author."""

    __tablename__ = "rule_configs"
    __table_args__ = (
        _link("created_by", "users"),
        CheckConstraint("version >= 1", name="version"),
        CheckConstraint(
            "is_system_default = (version = 1) AND is_system_default = (created_by IS NULL)",
            name="only_the_default_has_no_author",
        ),
        UniqueConstraint("org_id", "id"),
        UniqueConstraint("org_id", "version"),
    )

    id: Mapped[UUID] = _id()
    org_id: Mapped[UUID] = _org()
    version: Mapped[int]
    params: Mapped[dict[str, Any]] = _json()  # numbers as text (engine.RuleConfig)
    is_system_default: Mapped[bool]
    created_by: Mapped[UUID | None]
    reason: Mapped[str | None] = _text()
    diff_from_previous: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    activated_at: Mapped[datetime] = _now()


class ReconciliationRun(Base):
    """One result of matching one invoice, with everything it was based on. Never changed: a new
    check adds a new run, and the highest `run_no` is the current one."""

    __tablename__ = "reconciliation_runs"
    __table_args__ = (
        _link("invoice_id", "invoices"),
        _link("rule_config_id", "rule_configs"),
        CheckConstraint(f"outcome IN {_OUTCOMES}", name="outcome"),
        UniqueConstraint("org_id", "id"),
        UniqueConstraint("org_id", "invoice_id", "run_no"),
        UniqueConstraint("org_id", "invoice_id", "id", "outcome"),  # a decision links to all
    )

    id: Mapped[UUID] = _id()
    org_id: Mapped[UUID] = _org()
    invoice_id: Mapped[UUID]
    run_no: Mapped[int]  # the invoice's first is 1
    rule_config_id: Mapped[UUID]
    outcome: Mapped[str] = mapped_column(Text)
    snapshot: Mapped[dict[str, Any]] = _json()  # engine.ReconInput
    snapshot_hash: Mapped[str] = mapped_column(Text)
    engine_version: Mapped[str] = mapped_column(Text)
    limits: Mapped[dict[str, Any]] = _json()  # the policy's params, as used
    not_checked: Mapped[list[str]] = mapped_column(JSONB)  # rules of the policy that didn't run
    created_at: Mapped[datetime] = _now()


class LineResultRow(Base):
    """What one invoice line was compared with."""

    __tablename__ = "line_results"
    __table_args__ = (
        _link("run_id", "reconciliation_runs"),
        _link("invoice_line_id", "invoice_lines"),
        _link("po_line_id", "po_lines"),
        CheckConstraint("mode IN ('three_way', 'two_way')", name="mode"),
        CheckConstraint(f"outcome IN {_OUTCOMES}", name="outcome"),
        UniqueConstraint("org_id", "id"),
        UniqueConstraint("org_id", "run_id", "line"),
    )

    id: Mapped[UUID] = _id()
    org_id: Mapped[UUID] = _org()
    run_id: Mapped[UUID]
    line: Mapped[int]
    invoice_line_id: Mapped[UUID]
    po_line_id: Mapped[UUID | None]
    po_line: Mapped[str | None] = _text()  # how the order names its line
    mode: Mapped[str | None] = _text()
    outcome: Mapped[str | None] = _text()  # null: there was no order to compare with
    ordered: Mapped[Decimal | None] = _number()
    accepted: Mapped[Decimal | None] = _number()
    invoiced: Mapped[Decimal | None] = _number()
    invoiced_before: Mapped[Decimal | None] = _number()  # on earlier invoices
    order_price: Mapped[Decimal | None] = _number()
    invoice_price: Mapped[Decimal | None] = _number()
    receipts: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)  # document_id and number


class Discrepancy(Base):
    """One reason for a result, with a sentence written by our code."""

    __tablename__ = "discrepancies"
    __table_args__ = (
        _link("run_id", "reconciliation_runs"),
        CheckConstraint(f"outcome IN {_OUTCOMES}", name="outcome"),
        CheckConstraint("num_nonnulls(rule_id, code) >= 1", name="rule_or_code"),
        UniqueConstraint("org_id", "id"),
        UniqueConstraint("org_id", "run_id", "position"),
    )

    id: Mapped[UUID] = _id()
    org_id: Mapped[UUID] = _org()
    run_id: Mapped[UUID]
    position: Mapped[int]  # worst first
    line: Mapped[int | None]  # null: the whole invoice
    outcome: Mapped[str] = mapped_column(Text)
    rule_id: Mapped[str | None] = _text()
    code: Mapped[str | None] = _text()  # a situation that has no rule of its own
    rule_version: Mapped[str] = mapped_column(Text)
    values: Mapped[dict[str, Any]] = _json()  # what was compared, as text
    difference: Mapped[Decimal | None] = _number()
    limits: Mapped[dict[str, Any]] = _json()
    sentence: Mapped[str] = mapped_column(Text)


class Investigation(Base):
    """The AI's explanation of one result. It decides nothing. One per result: a failed one is tried
    again with a higher `attempt`."""

    __tablename__ = "investigations"
    __table_args__ = (
        _link("invoice_id", "invoices"),
        _link("run_id", "reconciliation_runs"),
        _link("asked_by", "users"),
        CheckConstraint(
            "state IN ('waiting', 'done', 'insufficient_evidence', 'unusable', 'failed')",
            name="state",
        ),
        CheckConstraint("(state = 'failed') = (error IS NOT NULL)", name="error"),
        CheckConstraint("(state = 'waiting') = (finished_at IS NULL)", name="finished_at"),
        CheckConstraint(
            "state NOT IN ('done', 'unusable') OR (evidence IS NOT NULL AND answer IS NOT NULL"
            " AND checked IS NOT NULL AND model IS NOT NULL AND prompt_version IS NOT NULL)",
            name="answer",
        ),
        UniqueConstraint("org_id", "id"),
        UniqueConstraint("org_id", "run_id"),
        Index(None, "org_id", "invoice_id"),
    )

    id: Mapped[UUID] = _id()
    org_id: Mapped[UUID] = _org()
    invoice_id: Mapped[UUID]
    run_id: Mapped[UUID]
    attempt: Mapped[int] = mapped_column(server_default=text("1"))
    state: Mapped[str] = mapped_column(Text)  # mizan.investigation.job.ExplanationState
    error: Mapped[str | None] = _text()
    evidence: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    answer: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))  # as it came
    checked: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    keyword_only: Mapped[bool] = mapped_column(server_default=false())
    model: Mapped[str | None] = _text()
    prompt_version: Mapped[str | None] = _text()
    asked_by: Mapped[UUID | None]  # null: a client app
    asked_at: Mapped[datetime] = _now()
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AskQuestion(Base):
    """One question to Ask Mizan, with its steps and its answer. Only the person who asked may see
    it: row-level security keeps other clients out, and mizan.questions other people."""

    __tablename__ = "ask_questions"
    __table_args__ = (
        _link("asked_by", "users"),
        CheckConstraint(
            "state IN ('waiting', 'answered', 'asked_back', 'cannot', 'unusable', 'failed')",
            name="state",
        ),
        CheckConstraint("(state = 'failed') = (error IS NOT NULL)", name="error"),
        CheckConstraint("(state = 'waiting') = (finished_at IS NULL)", name="finished_at"),
        CheckConstraint(
            "state NOT IN ('answered', 'asked_back', 'cannot') OR (answer IS NOT NULL"
            " AND checked IS NOT NULL AND model IS NOT NULL AND prompt_version IS NOT NULL)",
            name="answer",
        ),
        CheckConstraint("char_length(question) BETWEEN 1 AND 1000", name="question"),
        UniqueConstraint("org_id", "id"),
        Index(None, "org_id", "conversation_id", "created_at"),
        # One question at a time in a conversation.
        Index(
            "uq_ask_questions_waiting", "org_id", "conversation_id", unique=True,
            postgresql_where=text("state = 'waiting'"),
        ),
    )  # fmt: skip

    id: Mapped[UUID] = _id()
    org_id: Mapped[UUID] = _org()
    conversation_id: Mapped[UUID]
    asked_by: Mapped[UUID]
    question: Mapped[str] = mapped_column(Text)  # masked
    attempt: Mapped[int] = mapped_column(server_default=text("1"))
    state: Mapped[str] = mapped_column(Text)  # mizan.ask.job.AskState
    error: Mapped[str | None] = _text()
    steps: Mapped[list[Any]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    answer: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))  # as it came
    checked: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    model: Mapped[str | None] = _text()
    prompt_version: Mapped[str | None] = _text()
    created_at: Mapped[datetime] = _now()
    asked_at: Mapped[datetime] = _now()  # again with each Retry
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # by the worker
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Case(Base):
    """The exception of an invoice that didn't match. One per invoice. `closed`: by itself, because
    the invoice matches now. That is no decision: nobody has cleared or approved it."""

    __tablename__ = "cases"
    __table_args__ = (
        _link("invoice_id", "invoices"),
        CheckConstraint("status IN ('open', 'closed', 'decided')", name="status"),
        CheckConstraint(
            "(status = 'closed') = (closed_because IS NOT NULL)", name="closed_because"
        ),
        UniqueConstraint("org_id", "id"),
        UniqueConstraint("org_id", "invoice_id"),
    )

    id: Mapped[UUID] = _id()
    org_id: Mapped[UUID] = _org()
    invoice_id: Mapped[UUID]
    status: Mapped[str] = mapped_column(Text, server_default="open")
    # The codes of the reasons it was open for, when it closed by itself. Empty: it never was open,
    # and exists because its invoice was linked to a row of the tracker.
    closed_because: Mapped[list[str] | None] = mapped_column(JSONB(none_as_null=True))
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now()


# Migration 0013 has its own copy, because an applied migration never changes.
APPROVAL_RULES = {
    "decision": "decision IN ('cleared', 'approve_as_invoiced', 'approve_with_adjustment', 'hold',"
    " 'reject')",
    # What matches is cleared, and never approved. What is on HOLD must be solved first.
    "outcome": "CASE WHEN decision = 'cleared' THEN outcome IN ('MATCHED',"
    " 'MATCHED_WITHIN_TOLERANCE') WHEN decision IN ('approve_as_invoiced',"
    " 'approve_with_adjustment') THEN outcome IN ('MISMATCH', 'INCOMPLETE', 'NEEDS_REVIEW')"
    " ELSE true END",
    "reason": "decision IN ('cleared', 'approve_with_adjustment')"
    " OR btrim(coalesce(reason, '')) <> ''",
    "amount": "CASE WHEN decision IN ('hold', 'reject')"
    " THEN approved_amount IS NULL AND invoice_total IS NULL"
    " WHEN decision = 'approve_with_adjustment' THEN coalesce(approved_amount > 0"
    " AND approved_amount <= invoice_total AND approved_amount = round(approved_amount, 2), false)"
    " ELSE coalesce(approved_amount > 0 AND approved_amount = invoice_total, false) END",
    "adjustment": "CASE WHEN decision = 'approve_with_adjustment'"
    " THEN coalesce(reason_code IN ('qty_short_received', 'price_above_po',"
    " 'awaiting_credit_note', 'other') AND btrim(basis) <> '', false)"
    " ELSE reason_code IS NULL AND basis IS NULL END",
}


class Approval(Base):
    """A person's decision, and the run it was based on. Never changed. The rules that need more
    than this row, such as who may decide, are in mizan.results."""

    __tablename__ = "approvals"
    __table_args__ = (
        _link("case_id", "cases"),
        _link("decided_by", "users"),
        ForeignKeyConstraint(
            ["org_id", "invoice_id", "run_id", "outcome"],
            [
                "reconciliation_runs.org_id",
                "reconciliation_runs.invoice_id",
                "reconciliation_runs.id",
                "reconciliation_runs.outcome",
            ],
            name="fk_approvals_run_and_outcome",
        ),
        *(CheckConstraint(rule, name=name) for name, rule in APPROVAL_RULES.items()),
        UniqueConstraint("org_id", "id"),
        UniqueConstraint("org_id", "case_id", "id"),
        Index(None, "org_id", "invoice_id", "created_at"),
        Index(
            "uq_approvals_one_final", "org_id", "invoice_id", unique=True,
            postgresql_where=text("decision <> 'hold'"),
        ),
    )  # fmt: skip

    id: Mapped[UUID] = _id()
    org_id: Mapped[UUID] = _org()
    case_id: Mapped[UUID]
    invoice_id: Mapped[UUID]
    run_id: Mapped[UUID]
    outcome: Mapped[str] = mapped_column(Text)  # of that run
    decision: Mapped[str] = mapped_column(Text)
    reason: Mapped[str | None] = _text()
    # Only if it is cleared or approved: what the invoice asks for, and what may be paid.
    invoice_total: Mapped[Decimal | None] = _number()
    approved_amount: Mapped[Decimal | None] = _number()
    reason_code: Mapped[str | None] = _text()  # these two only for an adjustment
    basis: Mapped[str | None] = _text()
    decided_by: Mapped[UUID]
    created_at: Mapped[datetime] = _now()


# ---- Google (mizan.google_connection) ----


class OauthCredential(Base):
    """The client's one connection to Google. Its refresh token is encrypted, and is gone once it
    is disconnected. An access token is never stored."""

    __tablename__ = "oauth_credentials"
    __table_args__ = (
        _link("connected_by", "users"),
        CheckConstraint(
            "status IN ('connected', 'needs_reconnect', 'disconnected')", name="status"
        ),
        CheckConstraint(
            "(status = 'disconnected') = (refresh_token_encrypted IS NULL)", name="token"
        ),
        UniqueConstraint("org_id", "id"),
        UniqueConstraint("org_id"),
    )

    id: Mapped[UUID] = _id()
    org_id: Mapped[UUID] = _org()
    status: Mapped[str] = mapped_column(Text)
    account_id: Mapped[str] = mapped_column(Text)  # Google's own number for the account
    account_email: Mapped[str] = mapped_column(Text)
    refresh_token_encrypted: Mapped[bytes | None] = mapped_column(LargeBinary)
    connected_by: Mapped[UUID]
    connected_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now()


class OauthState(Base):
    """One click on Connect that hasn't come back from Google. Deleted when it is used."""

    __tablename__ = "oauth_states"
    __table_args__ = (
        _link("user_id", "users"),
        UniqueConstraint("org_id", "id"),
        UniqueConstraint("org_id", "state_hash"),
    )

    id: Mapped[UUID] = _id()
    org_id: Mapped[UUID] = _org()
    user_id: Mapped[UUID]
    state_hash: Mapped[str] = mapped_column(Text)
    session_hash: Mapped[str] = mapped_column(Text)
    verifier_encrypted: Mapped[bytes] = mapped_column(LargeBinary)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class IntegrationCall(Base):
    """One attempt at calling Google. Never holds what was sent or answered."""

    __tablename__ = "integration_calls"
    __table_args__ = (
        UniqueConstraint("org_id", "id"),
        Index(None, "org_id", "created_at"),
    )

    id: Mapped[UUID] = _id()
    org_id: Mapped[UUID] = _org()
    provider: Mapped[str] = mapped_column(Text)
    operation: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)  # ok, or the kind of failure
    latency_ms: Mapped[int]
    request_id: Mapped[str | None] = _text()
    created_at: Mapped[datetime] = _now()


# ---- The tracker (mizan.tracker) ----


class TrackerConnection(Base):
    """A worksheet that the admin has chosen and prepared. One is in use: the others were replaced
    by it. `paused`: its headers have changed, so nothing is written until the admin confirms."""

    __tablename__ = "tracker_connections"
    __table_args__ = (
        _link("prepared_by", "users"),
        CheckConstraint("status IN ('ready', 'paused')", name="status"),
        UniqueConstraint("org_id", "id"),
        Index(
            "uq_tracker_connections_one_in_use", "org_id", unique=True,
            postgresql_where=text("replaced_at IS NULL"),
        ),
    )  # fmt: skip

    id: Mapped[UUID] = _id()
    org_id: Mapped[UUID] = _org()
    spreadsheet_id: Mapped[str] = mapped_column(Text)
    spreadsheet_name: Mapped[str] = mapped_column(Text)
    sheet_id: Mapped[int] = mapped_column(BigInteger)
    sheet_title: Mapped[str] = mapped_column(Text)
    column_map: Mapped[dict[str, Any]] = _json()  # our name for a column -> its number, from 0
    header_fingerprint: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default="ready")
    prepared_by: Mapped[UUID]
    prepared_at: Mapped[datetime] = _now()
    replaced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _now()


class TrackerRow(Base):
    """A row of the tracker that belongs to a case. The sheet holds the case's id in a hidden cell,
    and only that finds the row again."""

    __tablename__ = "tracker_rows"
    __table_args__ = (
        _link("connection_id", "tracker_connections"),
        _link("case_id", "cases"),
        UniqueConstraint("org_id", "id"),
        UniqueConstraint("org_id", "connection_id", "case_id"),
    )

    id: Mapped[UUID] = _id()
    org_id: Mapped[UUID] = _org()
    connection_id: Mapped[UUID]
    case_id: Mapped[UUID]
    # Mizan's own columns: what stood there when the row was linked or read again, and what Mizan
    # has written since. A cell that holds neither was changed by a person.
    last_seen_values: Mapped[dict[str, Any]] = _json()
    last_written_values: Mapped[dict[str, Any]] = mapped_column(
        JSONB, server_default=text("'{}'::jsonb")
    )
    created_by_mizan: Mapped[bool]
    linked_at: Mapped[datetime] = _now()


class SheetSyncRecord(Base):
    """One decision's way into the tracker (mizan.sync). The database refuses one without a
    decision, or with the decision of another case."""

    __tablename__ = "sheet_sync_records"
    __table_args__ = (
        _link("connection_id", "tracker_connections"),
        ForeignKeyConstraint(
            ["org_id", "case_id", "decision_id"],
            ["approvals.org_id", "approvals.case_id", "approvals.id"],
            name="fk_sheet_sync_records_decision",
        ),
        CheckConstraint(
            "status IN ('queued', 'written', 'failed', 'conflict', 'row_missing', 'left_out',"
            " 'paused', 'needs_reconnect', 'superseded')",
            name="status",
        ),
        CheckConstraint(
            "choice IN ('keep_tracker', 'use_mizan', 'leave_out', 'add_again')", name="choice"
        ),
        UniqueConstraint("org_id", "id"),
        UniqueConstraint("org_id", "connection_id", "decision_id"),
    )

    id: Mapped[UUID] = _id()
    org_id: Mapped[UUID] = _org()
    connection_id: Mapped[UUID]
    case_id: Mapped[UUID]
    decision_id: Mapped[UUID]
    status: Mapped[str] = mapped_column(Text, server_default="queued")
    reason: Mapped[str | None] = _text()  # a fixed code of ours
    # Goes up with every Retry and every choice. A job of an older attempt does nothing.
    attempt: Mapped[int] = mapped_column(server_default="1")
    # For a conflict: the column, the value in the tracker and the one from Mizan.
    conflicts: Mapped[list[dict[str, str]] | None] = mapped_column(JSONB(none_as_null=True))
    choice: Mapped[str | None] = _text()  # a person's, for the values in `conflicts`
    written_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now()


# ---- Emails to vendors (mizan.emails) ----


class VendorContact(Base):
    """An email address of a vendor. Only a Finance Manager adds one, never Mizan. A removed one
    stays here, because an email may have gone to it."""

    __tablename__ = "vendor_contacts"
    __table_args__ = (
        _link("vendor_id", "vendors"),
        _link("added_by", "users"),
        _link("removed_by", "users"),
        CheckConstraint(
            r"email ~ '^[^\s@,;<>]+@[^\s@,;<>]+$' AND email = lower(email)", name="email"
        ),
        CheckConstraint("(removed_by IS NULL) = (removed_at IS NULL)", name="removed"),
        UniqueConstraint("org_id", "id"),
        Index(
            "uq_vendor_contacts_in_use", "org_id", "vendor_id", "email", unique=True,
            postgresql_where=text("removed_at IS NULL"),
        ),
    )  # fmt: skip

    id: Mapped[UUID] = _id()
    org_id: Mapped[UUID] = _org()
    vendor_id: Mapped[UUID]
    email: Mapped[str] = mapped_column(Text)
    added_by: Mapped[UUID]
    added_at: Mapped[datetime] = _now()
    removed_by: Mapped[UUID | None]
    removed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class EmailMessage(Base):
    """One email about one result. `recipient`, `body` and `sha256` are what a person has confirmed,
    and exactly that is sent. Any change makes it a draft again, without them."""

    __tablename__ = "email_messages"
    __table_args__ = (
        _link("invoice_id", "invoices"),
        _link("run_id", "reconciliation_runs"),
        _link("contact_id", "vendor_contacts"),
        _link("created_by", "users"),
        _link("confirmed_by", "users"),
        _link("sent_by", "users"),
        _link("settled_by", "users"),
        CheckConstraint(
            "state IN ('writing', 'draft', 'confirmed', 'queued', 'sending', 'sent', 'failed',"
            " 'unknown')",
            name="state",
        ),
        CheckConstraint(
            "request IN ('explain', 'corrected_invoice', 'credit_note')", name="request"
        ),
        CheckConstraint(
            "CASE WHEN state IN ('writing', 'draft') THEN num_nonnulls(recipient, body, sha256,"
            " confirmed_by, confirmed_at) = 0 ELSE num_nonnulls(contact_id, recipient, body,"
            " sha256, confirmed_by, confirmed_at) = 6 END",
            name="confirmed",
        ),
        CheckConstraint(
            "state NOT IN ('sending', 'sent', 'unknown') OR num_nonnulls(sent_by, sending_at) = 2",
            name="sending",
        ),
        CheckConstraint("(state = 'sent') = (sent_at IS NOT NULL)", name="sent"),
        CheckConstraint("(state = 'writing') = (text IS NULL)", name="text"),
        CheckConstraint(
            r"subject !~ '[\r\n]' AND recipient !~ '[\s,;<>]'", name="one_line"
        ),
        UniqueConstraint("org_id", "id"),
        UniqueConstraint("org_id", "reference"),
        Index(None, "org_id", "invoice_id"),
        Index(
            "uq_email_messages_one_open", "org_id", "run_id", unique=True,
            postgresql_where=text("state <> 'sent'"),
        ),
    )  # fmt: skip

    id: Mapped[UUID] = _id()
    org_id: Mapped[UUID] = _org()
    invoice_id: Mapped[UUID]
    run_id: Mapped[UUID]
    contact_id: Mapped[UUID | None]  # null: a person still has to choose
    reference: Mapped[str] = mapped_column(Text)  # MZ-7F3K2, to find it in the Sent folder
    request: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(Text)  # mizan.emails.states.EmailState
    error: Mapped[str | None] = _text()  # for failed and unknown: a fixed code of ours
    version: Mapped[int] = mapped_column(server_default=text("1"))  # goes up with every change
    about: Mapped[dict[str, Any]] = _json()  # mizan.emails.facts.About, as it was then
    subject: Mapped[str] = mapped_column(Text)
    text: Mapped[str | None] = _text()  # between the greeting and the facts
    written_by: Mapped[str | None] = _text()  # ai or template, also after a person's changes
    template_because: Mapped[str | None] = _text()
    model: Mapped[str | None] = _text()
    prompt_version: Mapped[str | None] = _text()
    recipient: Mapped[str | None] = _text()
    body: Mapped[str | None] = _text()  # all of it
    sha256: Mapped[str | None] = _text()  # over recipient, subject and body
    provider_message_id: Mapped[str | None] = _text()
    created_by: Mapped[UUID]
    created_at: Mapped[datetime] = _now()
    confirmed_by: Mapped[UUID | None]
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sent_by: Mapped[UUID | None]
    sending_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    settled_by: Mapped[UUID | None]  # who said whether an unknown one was sent
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# ---- Policy search (mizan.search) ----


class Vector(UserDefinedType[Sequence[float]]):
    """pgvector's type. Reading one back isn't needed: Postgres does the comparing."""

    cache_ok = True

    def __init__(self, dimensions: int | None = None) -> None:
        self.dimensions = dimensions

    def get_col_spec(self, **_: Any) -> str:
        return f"vector({self.dimensions})"

    def bind_processor(self, dialect: Any) -> Any:
        return lambda numbers: None if numbers is None else vector_text(numbers)


def vector_text(numbers: Sequence[float]) -> str:
    return "[" + ",".join(map(repr, numbers)) + "]"


ischema_names["vector"] = Vector  # so that Alembic knows the type when it compares


class TextChunk(Base):
    """One section of a policy document, on one page. Never changed."""

    __tablename__ = "text_chunks"
    __table_args__ = (
        _link("document_id", "documents"),
        _link("vendor_id", "vendors"),
        CheckConstraint("page_no >= 1", name="page_no"),
        CheckConstraint("valid_to >= valid_from", name="valid"),
        UniqueConstraint("org_id", "id"),
        UniqueConstraint("org_id", "document_id", "chunker_version", "position"),
    )

    id: Mapped[UUID] = _id()
    org_id: Mapped[UUID] = _org()
    document_id: Mapped[UUID]
    chunker_version: Mapped[str] = mapped_column(Text)
    position: Mapped[int]  # in the document, from 1
    page_no: Mapped[int]
    title: Mapped[str] = mapped_column(Text)  # the document's
    heading: Mapped[str] = mapped_column(Text)
    text: Mapped[str] = mapped_column(Text)  # from the PDF itself, never from an AI
    document_version: Mapped[int]
    valid_from: Mapped[date]
    valid_to: Mapped[date | None]  # the last day; null: no end
    vendor_id: Mapped[UUID | None]  # null: for every vendor
    words: Mapped[Any] = mapped_column(
        TSVECTOR,
        Computed(
            "setweight(to_tsvector('english'::regconfig, heading), 'A')"
            " || setweight(to_tsvector('english'::regconfig, text), 'D')",
            persisted=True,
        ),
        deferred=True,
    )
    created_at: Mapped[datetime] = _now()


class ChunkEmbedding(Base):
    """What a section means, as numbers. Only embeddings with the same model, size and text format
    may be compared, so each one says all three. Never changed."""

    __tablename__ = "chunk_embeddings"
    __table_args__ = (
        _link("chunk_id", "text_chunks"),
        CheckConstraint("dimensions = vector_dims(embedding)", name="dimensions"),
        UniqueConstraint("org_id", "id"),
        UniqueConstraint("org_id", "chunk_id", "model", "dimensions", "text_format"),
    )

    id: Mapped[UUID] = _id()
    org_id: Mapped[UUID] = _org()
    chunk_id: Mapped[UUID]
    model: Mapped[str] = mapped_column(Text)
    dimensions: Mapped[int]
    text_format: Mapped[str] = mapped_column(Text)
    text_hash: Mapped[str] = mapped_column(Text)  # of the text as it was sent
    embedding: Mapped[Any] = mapped_column(Vector(1024), deferred=True)
    created_at: Mapped[datetime] = _now()


class EmbeddingCall(Base):
    """One attempt at asking for embeddings, saved like an LlmCall. Never holds a text."""

    __tablename__ = "embedding_calls"
    __table_args__ = (
        _link("document_id", "documents"),
        CheckConstraint("purpose IN ('document', 'question')", name="purpose"),
        CheckConstraint("cost_usd >= 0", name="cost_usd"),
        UniqueConstraint("org_id", "id"),
        Index(None, "org_id", "created_at"),
    )

    id: Mapped[UUID] = _id()
    org_id: Mapped[UUID] = _org()
    document_id: Mapped[UUID | None]
    purpose: Mapped[str] = mapped_column(Text)
    provider: Mapped[str] = mapped_column(Text)
    model: Mapped[str] = mapped_column(Text)
    text_format: Mapped[str] = mapped_column(Text)
    texts: Mapped[int]  # how many were sent
    status: Mapped[str] = mapped_column(Text)  # started, ok, or what went wrong (mizan.external)
    input_tokens: Mapped[int | None]
    cost_usd: Mapped[Decimal] = mapped_column(Numeric)
    is_worst_case: Mapped[bool]  # how many tokens were used isn't known
    price_version: Mapped[str] = mapped_column(Text)
    latency_ms: Mapped[int | None]
    request_id: Mapped[str | None] = _text()
    created_at: Mapped[datetime] = _now()
