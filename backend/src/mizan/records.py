"""Saves what was read, fills the orders, receipts and invoices from it, and says what counts.

What was read is never overwritten: a person's correction is a row beside it, and `values_of` is the
only place that puts the two together. A document whose type is in doubt gets no record, so it can't
take part in matching until a person has chosen its type.
"""

from collections import defaultdict
from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import Row, func, select
from sqlalchemy.orm import Session

from mizan import jobs
from mizan.extraction.check import Reading
from mizan.extraction.fields import NUMERIC, SPECS, critical_cells, critical_header
from mizan.models import (
    BlankPage,
    Document,
    DocumentPage,
    ExtractedField,
    ExtractedLine,
    ExtractionRun,
    FieldCorrection,
    GoodsReceipt,
    GrnLine,
    Invoice,
    InvoiceLine,
    PoLine,
    PurchaseOrder,
)
from mizan.pdf import has_usable_text

Record = PurchaseOrder | GoodsReceipt | Invoice

_TABLES: Mapping[str, tuple[type[Any], type[Any], str]] = {
    "purchase_order": (PurchaseOrder, PoLine, "purchase_order_id"),
    "goods_receipt": (GoodsReceipt, GrnLine, "goods_receipt_id"),
    "invoice": (Invoice, InvoiceLine, "invoice_id"),
}


def record_of(db: Session, document: Document) -> Record | None:
    """Null until it was read, and while its type is in question."""
    if document.doc_type not in _TABLES:
        return None
    table = _TABLES[document.doc_type][0]
    record: Record | None = db.scalar(select(table).where(table.document_id == document.id))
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


def run_of(db: Session, document: Document) -> ExtractionRun | None:
    """The answer that the document's values come from: the one its record was filled from."""
    record = record_of(db, document)
    return db.get(ExtractionRun, record.run_id) if record else current_run(db, document)


# ---- The value in use. Every reader of a value, or of how sure it is, comes through here. ----


@dataclass(frozen=True)
class Current:
    """One value as it counts now: the latest correction, or else what was read."""

    raw_text: str | None  # as the AI read it; a correction never changes it
    read_value: str | None  # our reading of that
    value: str | None  # in use
    confidence: str
    problem: str | None
    needs_check: bool
    page: int | None
    evidence: str | None
    correction: FieldCorrection | None = None  # the latest
    change: FieldCorrection | None = None  # the one that gave the value; not a later confirmation

    @property
    def is_sure(self) -> bool:
        return self.confidence in ("verified", "human_confirmed")

    @property
    def is_seen(self) -> bool:
        """Somebody else could find it on the page too."""
        return self.correction is None or bool(self.correction.found_on_page)


@dataclass(frozen=True)
class CurrentRow:
    id: UUID
    kind: str  # line or charge
    position: int
    page: int
    evidence: str
    cells: Mapping[str, Current]


@dataclass(frozen=True)
class Values:
    doc_type: str
    header: Mapping[str, Current]
    rows: Sequence[CurrentRow]  # the table rows, then the other charges, in the printed order

    def everything(self) -> Iterator[Current]:
        yield from self.header.values()
        for row in self.rows:
            yield from row.cells.values()


def same_value(kind: str, a: str | None, b: str | None) -> bool:
    """120 and 120.00 are the same quantity."""
    if a is None or b is None or kind not in NUMERIC:
        return a == b
    return Decimal(a) == Decimal(b)


def is_changed(kind: str, value: Current) -> bool:
    """Does another value count now than the one that was read?"""
    if value.correction is None:
        return False
    if value.value is None and value.raw_text is not None:
        return True  # not printed, says a person, but something was read there
    return not same_value(kind, value.value, value.read_value)


def _now(read: Current, made: Sequence[FieldCorrection]) -> Current:
    """`made`: the oldest first."""
    if not made:
        return read
    correction = made[-1]
    return replace(
        read,
        value=correction.new_value,
        confidence="human_confirmed",
        problem="not_printed" if correction.new_value is None else None,
        needs_check=False,
        correction=correction,
        change=next((one for one in reversed(made) if one.action != "confirm"), None),
    )


def values_of(db: Session, run_id: UUID) -> Values:
    doc_type = db.scalars(select(ExtractionRun.doc_type).where(ExtractionRun.id == run_id)).one()
    corrections = defaultdict[tuple[UUID | None, str], list[FieldCorrection]](list)
    for made in db.scalars(
        select(FieldCorrection)
        .where(FieldCorrection.run_id == run_id)
        .order_by(FieldCorrection.document_version)
    ):
        corrections[made.extracted_line_id, made.name].append(made)
    fields = {
        field.name: field
        for field in db.scalars(select(ExtractedField).where(ExtractedField.run_id == run_id))
    }
    header = {}
    for name in SPECS[doc_type].header:
        if field := fields.get(name):
            read = Current(
                field.raw_text, field.value, field.value, field.confidence, field.problem,
                field.needs_check, field.page_no, field.evidence,
            )  # fmt: skip
            header[name] = _now(read, corrections.get((None, name), ()))
    if any(line is None for line, _ in corrections):
        # A correction can make another field critical. It never makes one less critical: a mark
        # goes away only when a person looks at that very field.
        for name in critical_header(doc_type, _printed(header)) & header.keys():
            if not header[name].is_sure:
                header[name] = replace(header[name], needs_check=True)
    lines = db.scalars(
        select(ExtractedLine)
        .where(ExtractedLine.run_id == run_id)
        .order_by(ExtractedLine.kind.desc(), ExtractedLine.position)
    )
    rows = [
        CurrentRow(
            line.id, line.kind, line.position, line.page_no, line.evidence,
            {
                name: _now(
                    Current(
                        cell["raw_text"], cell["value"], cell["value"], cell["confidence"],
                        cell["problem"], cell["needs_check"], line.page_no, None,
                    ),
                    corrections.get((line.id, name), ()),
                )
                for name, cell in line.cells.items()
            },
        )
        for line in lines
    ]  # fmt: skip
    return Values(doc_type, header, rows)


def _printed(header: Mapping[str, Current]) -> set[str]:
    return {
        name
        for name, field in header.items()
        if (field.raw_text if field.correction is None else field.value) is not None
    }


def critical_fields(values: Values) -> frozenset[str]:
    """The header fields that are critical as the document was read, or as it is now."""
    as_read = {name for name, field in values.header.items() if field.raw_text is not None}
    return critical_header(values.doc_type, as_read) | critical_header(
        values.doc_type, _printed(values.header)
    )


def uncertain_critical_fields(db: Session, record: Record) -> list[str]:
    """In words: every critical field that is missing or not certain, in the header, on a line or
    in another charge. What a person has confirmed, corrected or marked "not printed" is settled."""

    def doubted(cells: Mapping[str, Current], critical: Collection[str]) -> list[str]:
        return [
            name.replace("_", " ").replace("gstin", "GSTIN")
            for name, value in cells.items()
            if name in critical and (value.needs_check or not value.is_sure)
        ]

    values = values_of(db, record.run_id)
    found = doubted(values.header, critical_fields(values))
    for row in values.rows:
        where = "line" if row.kind == "line" else "other charge"
        for name in doubted(row.cells, critical_cells(values.doc_type, row.kind)):
            found.append(f"{name} on {where} {row.position}")
    return found


# Not critical, but the rules use them, so a wrong one can make an invoice match: it pairs the wrong
# lines, skips the receipt, or agrees with a wrong tax, buyer, unit or total.
CHANGES_THE_RESULT = frozenset(
    {
        "item_code", "goods_or_service", "buyer_gstin", "place_of_supply", "currency", "unit",
        "discount", "round_off", "tax_rate", "cgst_rate", "cgst", "sgst_rate", "sgst",
        "igst_rate", "igst",
    }
)  # fmt: skip


def who_settled_critical_fields(db: Session, record: Record) -> set[UUID]:
    """Everyone who ever corrected or confirmed a critical field of this invoice, order or receipt.
    They may not clear or approve an invoice that uses it (policy, section 6)."""
    values = values_of(db, record.run_id)
    header = critical_fields(values)
    kinds = {row.id: row.kind for row in values.rows}
    made = db.scalars(select(FieldCorrection).where(FieldCorrection.run_id == record.run_id))
    return {
        one.corrected_by
        for one in made
        if one.name
        in (
            critical_cells(values.doc_type, kinds[one.extracted_line_id])
            if one.extracted_line_id
            else header
        )
    }


def who_changed_the_result(db: Session, record: Record) -> set[UUID]:
    """Everyone whose value counts now instead of the one that was read, where that can change the
    result. A value that was put back isn't changed."""
    values = values_of(db, record.run_id)
    spec = SPECS[values.doc_type]
    look = [(spec.header, critical_fields(values), values.header)]
    look += [(spec.line, critical_cells(values.doc_type, r.kind), r.cells) for r in values.rows]
    return {
        value.change.corrected_by
        for kinds, critical, cells in look
        for name, value in cells.items()
        if value.change
        and (name in critical or name in CHANGES_THE_RESULT)
        and is_changed(kinds[name], value)
    }


# ---- What follows from the values ----


def unreadable_pages(db: Session, document_id: UUID) -> list[int]:
    """Pages without text, also after OCR. A row on one could be missing, so no value that a person
    confirms makes up for it. Only a Finance Manager who says that the page is blank does."""
    blank = {page.page_no for page in blank_pages(db, document_id)}
    pages = db.execute(
        select(DocumentPage.page_no, DocumentPage.text)
        .where(DocumentPage.document_id == document_id)
        .order_by(DocumentPage.page_no)
    )
    return [n for n, page in pages if n not in blank and not has_usable_text([page])]


def blank_pages(db: Session, document_id: UUID) -> Sequence[BlankPage]:
    return db.scalars(
        select(BlankPage).where(BlankPage.document_id == document_id).order_by(BlankPage.page_no)
    ).all()


def scanned_pages(db: Session, document_id: UUID) -> list[int]:
    """Pages whose text comes from OCR."""
    pages = select(DocumentPage.page_no).where(
        DocumentPage.document_id == document_id, DocumentPage.text_source == "ocr"
    )
    return list(db.scalars(pages.order_by(DocumentPage.page_no)))


def turned_pages(db: Session, document_id: UUID) -> Sequence[Row[int, int]]:
    """Scans that Mizan turned to read them: page_no and turned."""
    return db.execute(
        select(DocumentPage.page_no, DocumentPage.turned)
        .where(DocumentPage.document_id == document_id, DocumentPage.turned != 0)
        .order_by(DocumentPage.page_no)
    ).all()


def show_values(db: Session, document: Document, values: Values) -> None:
    """Copies the number and the name to the document, for the list and its search, and says
    whether a person still has to look at it."""
    document.document_number = values.header["document_number"].value
    document.vendor_name = values.header["vendor_name"].value
    in_doubt = (
        document.type_mismatch
        or not any(row.kind == "line" for row in values.rows)
        or any(each.needs_check for each in values.everything())
        or bool(unreadable_pages(db, document.id))
    )
    document.status, document.failure_reason = ("needs_review" if in_doubt else "extracted"), None
    document.updated_at = func.now()


def new_version(document: Document) -> None:
    """Whoever is looking at an older version can no longer save on top of it."""
    document.version = Document.version + 1


def save_reading(db: Session, document: Document, run: ExtractionRun, reading: Reading) -> None:
    """In the caller's transaction. Safe to run twice."""
    saved = select(ExtractedField.id).where(ExtractedField.run_id == run.id).limit(1)
    if db.scalar(saved) is None:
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
    show_values(db, document, values_of(db, run.id))
    new_version(document)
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


def _columns(doc_type: str, kind: str, cells: Mapping[str, str | None]) -> dict[str, Any]:
    """The cells of one row, as the columns of its table."""
    columns = _typed(SPECS[doc_type].line, cells)
    if "goods_or_service" in columns:
        supply = columns.pop("goods_or_service")
        columns["receipt_required"] = None if supply is None else supply == "goods"
    if doc_type == "invoice":
        columns["line_kind"] = "item" if kind == "line" else "other_charge"
    return columns


def fill_record(db: Session, document: Document, run: ExtractionRun) -> None:
    """The order, receipt or invoice, from the saved values. Does nothing if it is there."""
    record_table, line_table, parent = _TABLES[document.doc_type]
    if db.scalar(select(record_table.id).where(record_table.document_id == document.id)):
        return
    values = values_of(db, run.id)
    header = {name: field.value for name, field in values.header.items()}
    record = record_table(
        document_id=document.id, run_id=run.id, **_typed(SPECS[document.doc_type].header, header)
    )
    db.add(record)
    db.flush()
    for position, row in enumerate(values.rows, start=1):
        cells = {name: cell.value for name, cell in row.cells.items()}
        columns = _columns(document.doc_type, row.kind, cells)
        db.add(
            line_table(
                **{parent: record.id}, extracted_line_id=row.id, position=position, **columns
            )
        )
    db.flush()
    # Files are read in any order, so each one starts a check of its order's invoices.
    payload = {"document_id": str(document.id)}  # not the order's number, which is document text
    key = f"{check_prefix(document.id)}{run.id}"
    jobs.enqueue(db, "reconcile", payload, org_id=document.org_id, key=key)


def update_record(
    db: Session, document: Document, record: Record, row: CurrentRow | None, name: str,
    value: str | None,
) -> None:  # fmt: skip
    """Puts one corrected value into the order, receipt or invoice. `row`: null for the header."""
    if row is None:
        columns, target = _typed(SPECS[document.doc_type].header, {name: value}), record
    else:
        line_table = _TABLES[document.doc_type][1]
        columns = _columns(document.doc_type, row.kind, {name: value})
        target = db.scalars(select(line_table).where(line_table.extracted_line_id == row.id)).one()
    for column, typed in columns.items():
        setattr(target, column, typed)
