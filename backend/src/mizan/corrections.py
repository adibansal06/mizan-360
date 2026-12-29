"""A person confirms or corrects what was read from a document (ARCHITECTURE F3, policy section 6).

What was read is never changed. Each change is a row beside it, and `records.values_of` says which
value counts.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Path
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import select
from sqlalchemy.orm import Session

from mizan import audit, pdf, records, vendors
from mizan.auth import CurrentUser, Principal, require
from mizan.db import Db
from mizan.documents import (
    UPLOAD_PATH,
    CorrectionAction,
    Corrector,
    DocumentDetail,
    LineKind,
    find_document,
    show_document,
)
from mizan.errors import ApiError, FieldProblem, error_responses
from mizan.extraction import parse
from mizan.extraction.fields import SPECS
from mizan.extraction.printed import is_printed
from mizan.models import BlankPage, Document, DocumentPage, FieldCorrection, User
from mizan.pdf import has_usable_text
from mizan.policy import Permission, Role, is_allowed
from mizan.reconciliation import runs
from mizan.records import CurrentRow, Record, Values

router = APIRouter(prefix=UPLOAD_PATH, tags=["corrections"])

BlankMarker = Annotated[Principal, Depends(require(Permission.MARK_BLANK_PAGE))]

# A document always has these, so nobody can say that one isn't printed.
_ALWAYS_PRINTED = frozenset({"document_number", "document_date", "grand_total"})


class RowRef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: LineKind
    position: int


_Text = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=1000, pattern=r"^[^\x00]*$")
]


class ChangeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(max_length=100, description="The field, as in `fields` or in `cells`.")
    line: RowRef | None = Field(default=None, description="The row, for a cell. Null: `fields`.")
    action: CorrectionAction = Field(
        description="`confirm`: the value is right as it is. `correct`: use `value` instead."
        " `not_printed`: it isn't on the document. That is only for `fields`, and never for the"
        " number, the date or the grand total."
    )
    value: _Text | None = Field(
        default=None,
        description="Only to correct. Read in the same way as a printed one. A date must be"
        " YYYY-MM-DD.",
    )
    reason: _Text | None = Field(
        default=None, description="Required if the value changes. Optional if it is confirmed."
    )


class CorrectionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = Field(description="`version` of the document as you see it.")
    changes: list[ChangeIn] = Field(min_length=1, max_length=200)


@dataclass(frozen=True)
class _Change:
    """One change that may be saved."""

    label: str  # says where, and never holds a value
    row: CurrentRow | None
    name: str
    action: CorrectionAction
    old: str | None
    new: str | None
    reason: str | None


def _label(change: ChangeIn) -> str:
    line = change.line
    return f"{line.kind}.{line.position}.{change.name}" if line else change.name


class _Refused(Exception):
    """The code says why. It never contains the value."""


def _typed_value(kind: str, text: str | None) -> str:
    if not text:
        raise _Refused("value_required")
    if kind == "date" and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text, re.ASCII):
        raise _Refused("invalid_date")  # 03/04 is never guessed
    try:
        return parse.to_value(kind, text)
    except parse.Unreadable as exc:
        raise _Refused(exc.code) from None


def _check(doc_type: str, values: Values, change: ChangeIn) -> _Change:
    spec, row, cells = SPECS[doc_type], None, values.header
    if change.line:
        wanted = (change.line.kind, change.line.position)
        row = next((r for r in values.rows if (r.kind, r.position) == wanted), None)
        cells = row.cells if row else {}
    now = cells.get(change.name)
    if now is None:
        raise _Refused("no_such_field")
    kind = (spec.line if row else spec.header)[change.name]
    if change.action is not CorrectionAction.CORRECT and change.value is not None:
        raise _Refused("value_not_expected")
    if change.action is CorrectionAction.CONFIRM:
        if now.value is None:
            raise _Refused("nothing_to_confirm")
        new = now.value
    elif change.action is CorrectionAction.CORRECT:
        new = _typed_value(kind, change.value)
        if records.same_value(kind, new, now.value):
            raise _Refused("same_value")
    else:
        if row or change.name in _ALWAYS_PRINTED:
            raise _Refused("must_be_printed")
        new = None
    if new != now.value and not change.reason:
        raise _Refused("reason_required")
    return _Change(
        _label(change), row, change.name, change.action, now.value, new, change.reason or None
    )


def _check_all(doc_type: str, values: Values, changes: Sequence[ChangeIn]) -> list[_Change]:
    """All of them, or a 422 that names every field that can't be saved."""
    good, problems, seen = [], [], set()
    for change in changes:
        label = _label(change)
        try:
            if label in seen:
                raise _Refused("twice")
            seen.add(label)
            good.append(_check(doc_type, values, change))
        except _Refused as exc:
            problems.append(FieldProblem(field=label, problem=str(exc)))
    if problems:
        raise ApiError(
            422, "invalid_fields", "Some values can't be saved, so nothing was", details=problems
        )
    return good


def _new_number(document: Document, changes: Sequence[_Change], old: str | None) -> str | None:
    """The order's number after these changes."""
    name = "document_number" if document.doc_type == "purchase_order" else "po_reference"
    return next((c.new for c in changes if c.row is None and c.name == name), old)


@router.patch(
    "/{document_id}/fields",
    summary="Confirm or correct what was read",
    responses=error_responses(401, 403, 404, 409, 422),
)
def correct_fields(
    db: Db, principal: Corrector, user: CurrentUser, document_id: UUID, body: CorrectionIn
) -> DocumentDetail:
    """Only a logged-in person. All changes are saved, or none. What was read stays, beside who
    changed it, when and why. The rules still check a person's value, and every undecided invoice
    that depends on this document is checked again.

    A corrected GSTIN also looks for the document's vendor again.

    409: `document_changed` (load it again first) · `type_in_question` · `not_read_yet` ·
    `already_decided`. 422 `invalid_fields` names each field and its problem. 403
    `manager_required`: only a Finance Manager can say that an order's line is a service, because
    then no goods receipt is needed.
    """
    document = find_document(db, document_id)
    # The vendors first, then the orders, as everywhere (mizan.vendors). While we have the first,
    # nobody else can correct a document of this client, so its order's number can't change.
    vendors.lock(db, document.org_id)
    db.refresh(document)
    if document.type_mismatch:
        raise ApiError(409, "type_in_question", "Choose what this document is first")
    record = records.record_of(db, document)
    if record is None:
        raise ApiError(409, "not_read_yet", "This document hasn't been read yet")
    if document.version != body.version:
        raise _changed()  # before the values: they may be about something else by now
    values = records.values_of(db, record.run_id)
    changes = _check_all(document.doc_type, values, body.changes)
    if any(c.name == "goods_or_service" and c.new == "service" for c in changes) and not (
        is_allowed(Role(user.role), Permission.SKIP_RECEIPT)
    ):
        raise ApiError(
            403, "manager_required",
            "Only a Finance Manager can say that this is a service, because then no goods receipt"
            " is needed",
        )  # fmt: skip

    old = runs.order_number(db, document.id)
    numbers = {old, _new_number(document, changes, old)}
    runs.lock_orders(db, document, numbers)
    db.refresh(document, with_for_update=True)
    if document.version != body.version:  # its vendor changed while we waited
        raise _changed()
    if runs.keeps_from_correcting(db, document, numbers):
        raise ApiError(
            409, "already_decided",
            "This invoice, or one that uses this document, is already decided",
        )  # fmt: skip

    _save(db, document, record, changes, user)
    corrected = {change.name for change in changes if change.row is None}
    others = vendors.after_correction(db, document, corrected, user)
    waiting = {invoice.document_id for invoice in runs.undecided_invoices(db, numbers)}
    # Always the document itself too: its order's other documents may be waiting for a vendor.
    vendors.check_documents(db, document.org_id, {document.id, *waiting, *others})
    db.flush()
    db.refresh(document)
    result = show_document(db, document)
    db.commit()
    return result


def _changed() -> ApiError:
    return ApiError(
        409, "document_changed", "This changed while you were editing. Nothing was saved"
    )


def _save(
    db: Session, document: Document, record: Record, changes: Sequence[_Change], user: User
) -> None:
    kinds = SPECS[document.doc_type]
    pages = db.scalars(
        select(DocumentPage.text).where(DocumentPage.document_id == document.id)
    ).all()
    records.new_version(document)
    db.flush()
    db.refresh(document)
    made = []
    for change in changes:
        kind = (kinds.line if change.row else kinds.header)[change.name]
        correction = FieldCorrection(
            document_id=document.id,
            run_id=record.run_id,
            extracted_line_id=change.row.id if change.row else None,
            name=change.name,
            action=change.action.value,
            old_value=change.old,
            new_value=change.new,
            found_on_page=None if change.new is None else is_printed(pages, kind, change.new),
            reason=change.reason,
            corrected_by=user.id,
            document_version=document.version,
        )
        db.add(correction)
        made.append(correction)
        records.update_record(db, document, record, change.row, change.name, change.new)
    db.flush()
    records.show_values(db, document, records.values_of(db, record.run_id))
    audit.record(
        db, "document.fields_corrected", entity_type="document", entity_id=document.id,
        org_id=document.org_id, actor=user,
        # Never a value, and not the reason either: it is free text that can quote one.
        after={
            "fields": [
                {"field": change.label, "action": change.action.value, "id": str(row.id)}
                for change, row in zip(changes, made, strict=True)
            ]
        },
    )  # fmt: skip


# ---- A blank page ----


class BlankIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = Field(description="`version` of the document as you see it.")


@router.post(
    "/{document_id}/pages/{page_no}/blank",
    summary="Say that an unreadable page is blank",
    responses=error_responses(401, 403, 404, 409, 422),
)
def mark_blank(
    db: Db, principal: BlankMarker, user: CurrentUser, document_id: UUID,
    page_no: Annotated[int, Path(ge=1, le=pdf.MAX_PAGES)], body: BlankIn,
) -> DocumentDetail:  # fmt: skip
    """Only a logged-in Finance Manager, after looking at `GET .../pages/{page_no}/image`. Scanners
    often add an empty back page, and a page that nobody can read keeps the document in review.
    This can't be undone. Every undecided invoice that depends on the document is checked again.

    409: `page_has_text` · `already_blank` · `whole_document` (no page has readable text) ·
    `document_changed` (load it again first) · `type_in_question` · `not_read_yet` ·
    `already_decided`.
    """
    document = find_document(db, document_id)
    vendors.lock(db, document.org_id)
    runs.lock_order_of(db, document)
    db.refresh(document, with_for_update=True)
    of_document = select(DocumentPage.page_no, DocumentPage.text).where(
        DocumentPage.document_id == document.id
    )
    pages = {number: words for number, words in db.execute(of_document)}
    if page_no not in pages:
        raise ApiError(404, "not_found", "Not found")
    if document.version != body.version:
        raise _changed()
    if any(page.page_no == page_no for page in records.blank_pages(db, document.id)):
        raise ApiError(409, "already_blank", "This page is already marked as blank")
    if not has_usable_text(list(pages.values())):
        raise ApiError(409, "whole_document", "No page of this document can be read, so its pages"
                       " can't be marked as blank. Upload a clearer copy")  # fmt: skip
    if page_no not in records.unreadable_pages(db, document.id):
        raise ApiError(409, "page_has_text", "This page has readable text, so it isn't blank")
    if document.type_mismatch:
        raise ApiError(409, "type_in_question", "Choose what this document is first")
    record = records.record_of(db, document)
    if record is None:
        raise ApiError(409, "not_read_yet", "This document hasn't been read yet")
    numbers = [runs.order_number(db, document.id)]
    if runs.keeps_from_correcting(db, document, numbers):
        raise ApiError(
            409, "already_decided",
            "This invoice, or one that uses this document, is already decided",
        )  # fmt: skip

    db.add(BlankPage(document_id=document.id, page_no=page_no, marked_by=user.id))
    records.new_version(document)
    db.flush()
    records.show_values(db, document, records.values_of(db, record.run_id))
    audit.record(
        db, "document.page_marked_blank", entity_type="document", entity_id=document.id,
        org_id=document.org_id, actor=user, after={"page_no": page_no},
    )  # fmt: skip
    waiting = {invoice.document_id for invoice in runs.undecided_invoices(db, numbers)}
    vendors.check_documents(db, document.org_id, {document.id, *waiting})
    db.flush()
    db.refresh(document)
    result = show_document(db, document)
    db.commit()
    return result
