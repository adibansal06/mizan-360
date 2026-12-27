"""Saves what was read, and fills the orders, receipts and invoices from it.

What was read is never overwritten. A document whose type is in doubt gets no record, so it can't
take part in matching until a person has chosen its type.
"""

from collections.abc import Mapping
from dataclasses import asdict
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from mizan import jobs
from mizan.extraction.check import Reading
from mizan.extraction.fields import NUMERIC, SPECS
from mizan.models import (
    Document,
    ExtractedField,
    ExtractedLine,
    ExtractionRun,
    GoodsReceipt,
    GrnLine,
    Invoice,
    InvoiceLine,
    PoLine,
    PurchaseOrder,
)

_TABLES: Mapping[str, tuple[type[Any], type[Any], str]] = {
    "purchase_order": (PurchaseOrder, PoLine, "purchase_order_id"),
    "goods_receipt": (GoodsReceipt, GrnLine, "goods_receipt_id"),
    "invoice": (Invoice, InvoiceLine, "invoice_id"),
}


def record_of(db: Session, document: Document) -> PurchaseOrder | GoodsReceipt | Invoice | None:
    """Null until it was read, and while its type is in question."""
    if document.doc_type not in _TABLES:
        return None
    table = _TABLES[document.doc_type][0]
    record: PurchaseOrder | GoodsReceipt | Invoice | None = db.scalar(
        select(table).where(table.document_id == document.id)
    )
    return record


def current_run(db: Session, document: Document) -> ExtractionRun | None:
    """The answer in use: the last usable one for the document's present type."""
    return db.scalar(
        select(ExtractionRun)
        .where(
            ExtractionRun.document_id == document.id,
            ExtractionRun.doc_type == document.doc_type,
            ExtractionRun.problems.is_(None),
        )
        .order_by(ExtractionRun.created_at.desc(), ExtractionRun.id.desc())
        .limit(1)
    )


def fields_of(db: Session, run: ExtractionRun) -> list[ExtractedField]:
    return list(db.scalars(select(ExtractedField).where(ExtractedField.run_id == run.id)))


def lines_of(db: Session, run: ExtractionRun) -> list[ExtractedLine]:
    """The table rows, then the other charges, each in the printed order."""
    return list(
        db.scalars(
            select(ExtractedLine)
            .where(ExtractedLine.run_id == run.id)
            .order_by(ExtractedLine.kind.desc(), ExtractedLine.position)
        )
    )


def save_reading(db: Session, document: Document, run: ExtractionRun, reading: Reading) -> None:
    """In the caller's transaction. Safe to run twice."""
    if not fields_of(db, run):
        for name, checked in reading.header.items():
            db.add(
                ExtractedField(
                    run_id=run.id,
                    name=name,
                    raw_text=checked.raw_text,
                    value=checked.value,
                    page_no=checked.page,
                    evidence=checked.evidence,
                    confidence=checked.confidence,
                    problem=checked.problem,
                    needs_check=checked.needs_check,
                )
            )
        for kind, rows in (("line", reading.lines), ("charge", reading.charges)):
            for position, row in enumerate(rows, start=1):
                cells = {name: asdict(cell) for name, cell in row.cells.items()}
                db.add(
                    ExtractedLine(
                        run_id=run.id, kind=kind, position=position, page_no=row.page,
                        evidence=row.evidence, cells=cells,
                    )
                )  # fmt: skip
        db.flush()
    document.detected_type = reading.detected_type
    document.document_number = reading.header["document_number"].value
    document.vendor_name = reading.header["vendor_name"].value
    in_doubt = reading.needs_review or document.type_mismatch
    document.status, document.failure_reason = ("needs_review" if in_doubt else "extracted"), None
    document.updated_at = func.now()
    if not document.type_mismatch:
        fill_record(db, document, run)


def check_prefix(document_id: UUID) -> str:
    """The start of the key of every check of this document. What follows is new for each reading
    and each change of its vendor: `enqueue` would drop a second job with the same key."""
    return f"reconcile:{document_id}:"


def _typed(kinds: Mapping[str, str], values: Mapping[str, str | None]) -> dict[str, Any]:
    """Text to Decimal and date, for the columns."""
    typed: dict[str, Any] = {}
    for name, value in values.items():
        kind = kinds[name]
        if value is None:
            typed[name] = None
        elif kind in NUMERIC:
            typed[name] = Decimal(value)
        else:
            typed[name] = date.fromisoformat(value) if kind == "date" else value
    return typed


def fill_record(db: Session, document: Document, run: ExtractionRun) -> None:
    """The order, receipt or invoice, from the saved values. Does nothing if it is there."""
    record_table, line_table, parent = _TABLES[document.doc_type]
    if db.scalar(select(record_table.id).where(record_table.document_id == document.id)):
        return
    spec = SPECS[document.doc_type]
    header = _typed(spec.header, {field.name: field.value for field in fields_of(db, run)})
    record = record_table(document_id=document.id, run_id=run.id, **header)
    db.add(record)
    db.flush()
    for position, row in enumerate(lines_of(db, run), start=1):
        cells = _typed(spec.line, {name: cell["value"] for name, cell in row.cells.items()})
        if document.doc_type == "purchase_order":
            supply = cells.pop("goods_or_service")
            cells["receipt_required"] = None if supply is None else supply == "goods"
        elif document.doc_type == "invoice":
            cells["line_kind"] = "item" if row.kind == "line" else "other_charge"
        db.add(
            line_table(**{parent: record.id}, extracted_line_id=row.id, position=position, **cells)
        )
    db.flush()
    # Files are read in any order, so each one starts a check of its order's invoices.
    payload = {"document_id": str(document.id)}  # not the order's number, which is document text
    key = f"{check_prefix(document.id)}{run.id}"
    jobs.enqueue(db, "reconcile", payload, org_id=document.org_id, key=key)
