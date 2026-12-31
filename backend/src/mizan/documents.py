"""Upload, find, open and retry documents (PRODUCT_REQUIREMENTS §3 nos. 1 and 11)."""

import hashlib
import re
from collections.abc import Iterable, Mapping
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Any, Literal
from urllib.parse import quote
from uuid import UUID

from anyio import CapacityLimiter, to_thread
from fastapi import APIRouter, Depends, File, Form, Path, Query, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from mizan import audit, jobs, listing, pdf, pictures, records
from mizan.auth import CurrentUser, Principal, require
from mizan.db import Db
from mizan.decisions import Decision
from mizan.errors import ApiError, error_responses
from mizan.jobs import ClaimedJob
from mizan.listing import Filters, Found, InvalidCursor, Sheet, Sort
from mizan.metrics import STEPS_OF, Acts, Step, StoppedBy
from mizan.models import Document, DocumentPage, User
from mizan.pdf import UnreadablePdf
from mizan.policy import Permission
from mizan.reconciliation import runs
from mizan.records import Current
from mizan.storage import blobs

MAX_FILE_BYTES = 15 * 1024 * 1024
UPLOAD_PATH = "/api/v1/documents"

router = APIRouter(prefix=UPLOAD_PATH, tags=["documents"])


class DocumentType(StrEnum):
    INVOICE = "invoice"
    PURCHASE_ORDER = "purchase_order"
    GOODS_RECEIPT = "goods_receipt"
    CREDIT_NOTE = "credit_note"


class DetectedType(StrEnum):
    """What the AI thinks a document is."""

    INVOICE = "invoice"
    PURCHASE_ORDER = "purchase_order"
    GOODS_RECEIPT = "goods_receipt"
    CREDIT_NOTE = "credit_note"
    OTHER = "other"


class DocumentStatus(StrEnum):
    """The states a document can reach so far. Later ones are added when they exist."""

    UPLOADED = "uploaded"
    PROCESSING = "processing"
    EXTRACTED = "extracted"
    NEEDS_REVIEW = "needs_review"
    FAILED = "failed"


class FailureReason(StrEnum):
    """Why a document is `failed`. Fixed codes, which the screens turn into sentences."""

    NO_TEXT_LAYER = "no_text_layer"  # only on documents from before OCR (Day 4)
    UNREADABLE_SCAN = "unreadable_scan"
    SCAN_FAILED = "scan_failed"
    DAMAGED_FILE = "damaged_file"
    AI_NOT_CONFIGURED = "ai_not_configured"
    AI_UNAVAILABLE = "ai_unavailable"
    BUDGET_EXCEEDED = "budget_exceeded"
    SCHEMA = "schema"
    WORKER_CRASHED = "worker_crashed"
    INTERNAL_ERROR = "internal_error"


class Outcome(StrEnum):
    MATCHED = "MATCHED"
    MATCHED_WITHIN_TOLERANCE = "MATCHED_WITHIN_TOLERANCE"
    NEEDS_REVIEW = "NEEDS_REVIEW"
    INCOMPLETE = "INCOMPLETE"
    MISMATCH = "MISMATCH"
    HOLD = "HOLD"


class DocumentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    doc_type: DocumentType
    status: DocumentStatus
    failure_reason: FailureReason | None = Field(
        description="Set only when the status is `failed`. `unreadable_scan`: no page is"
        " clear enough to read, whichever way it is turned. `scan_failed`: reading a scanned page"
        " took too long or crashed."
        " `no_text_layer`: a scan from before Mizan could read them; retry it."
        " `ai_unavailable`: the AI service didn't answer. `schema`: its answer couldn't be used."
        " `budget_exceeded`: the AI budget is used up. The file is safe,"
        " and `POST /documents/{id}/retry` tries again."
    )
    file_name: str = Field(description="The uploader's name for the file. Only a label.")
    page_count: int
    document_number: str | None = Field(description="Empty until the document has been read.")
    vendor_name: str | None = Field(description="As printed on the document. Empty until read.")
    detected_type: DetectedType | None = Field(description="What the AI thinks the document is.")
    type_mismatch: bool = Field(
        description="`detected_type` differs from `doc_type`. The document isn't matched until a"
        " person chooses the type."
    )
    created_at: datetime


class Confidence(StrEnum):
    VERIFIED = "verified"
    PLAUSIBLE = "plausible"
    LOW = "low"
    MISSING = "missing"
    HUMAN_CONFIRMED = "human_confirmed"


class CorrectionAction(StrEnum):
    CONFIRM = "confirm"
    CORRECT = "correct"
    NOT_PRINTED = "not_printed"


class CorrectionOut(BaseModel):
    action: CorrectionAction
    read_value: str | None = Field(description="What was read before any person changed it.")
    found_on_page: bool | None = Field(
        description="False: nobody can see this value in the document's text. Null: a person says"
        " that it isn't printed."
    )
    reason: str | None
    by: str
    at: datetime


class ValueOut(BaseModel):
    raw_text: str | None = Field(
        description="Exactly as read from the page. A correction never changes it."
    )
    value: str | None = Field(
        description="The value in use: an amount without signs and commas, or a date as YYYY-MM-DD."
        " Null if it isn't certain."
    )
    confidence: Confidence = Field(
        description="From our own checks, never from the AI. `verified`: found on the page and"
        " valid. `plausible`: valid, but not found where the AI said. `low`: not a valid value, or"
        " it can be read in two ways. `missing`: nothing was read. `human_confirmed`: a person"
        " confirmed or corrected it; see `correction`."
    )
    problem: str | None = Field(description="A fixed code that says why it isn't `verified`.")
    needs_check: bool = Field(description="A person must check this before it can be trusted.")
    correction: CorrectionOut | None = Field(description="The latest, by a person.")


class FieldOut(ValueOut):
    name: str
    page: int | None
    evidence: str | None = Field(description="The words on the page that show this value.")


class LineKind(StrEnum):
    LINE = "line"
    CHARGE = "charge"


class LineOut(BaseModel):
    kind: LineKind = Field(description="`charge`: a charge outside the table, such as freight.")
    position: int
    page: int
    evidence: str
    cells: dict[str, ValueOut]


class CheckStatus(StrEnum):
    WAITING = "waiting"
    DONE = "done"
    FAILED = "failed"


class BlankPageOut(BaseModel):
    page_no: int
    by: str
    at: datetime


class TurnedPageOut(BaseModel):
    page_no: int
    degrees: Literal[90, 180, 270] = Field(description="How far it was turned, clockwise.")


class DocumentDetail(DocumentOut):
    fields: list[FieldOut] = Field(description="Empty until the document has been read.")
    lines: list[LineOut]
    unreadable_pages: list[int] = Field(
        description="Pages that are too unclear to read. Nothing on them can be verified."
    )
    blank_pages: list[BlankPageOut] = Field(
        description="Pages without readable text that a Finance Manager has marked as blank."
    )
    scanned_pages: list[int] = Field(
        description="Pages without text of their own, which were read from their picture (OCR)."
        " Expect more values that a person must check."
    )
    turned_pages: list[TurnedPageOut] = Field(
        description="Scanned pages that lay sideways or upside down, so Mizan turned them. The"
        " page's picture is upright; the original file is unchanged."
    )
    check_status: CheckStatus | None = Field(
        description="Matching the invoices of this document's order, whichever document caused it."
        " Null: not started. `failed`: the document is fine, and `POST /documents/{id}/retry` tries"
        " again."
    )
    version: int = Field(
        description="Send this with a correction. It goes up with every change to the document."
    )


class UploadOut(BaseModel):
    document: DocumentOut
    already_uploaded: bool = Field(description="This exact file was already here. Nothing changed.")
    type_mismatch: bool = Field(
        description="It was uploaded before as another type: compare `document.doc_type` with"
        " `requested_type`. A person must choose."
    )
    requested_type: DocumentType


class ListedDocument(DocumentOut):
    vendor: str | None = Field(
        description="The linked vendor's name, or else the printed one. The list is sorted by it."
    )
    order_number: str | None = Field(
        description="The order that an invoice or a goods receipt names. Null for others."
    )
    total: Decimal | None = Field(
        description="The grand total of an invoice or an order. Null if it couldn't be read."
    )
    currency: str | None
    outcome: Outcome | None = Field(
        description="The newest result of an invoice. Null for other documents, and until the"
        " invoice has been checked. `MATCHED` means ready to clear, not approved."
    )
    decision: Decision | None = Field(
        description="The last decision about an invoice. Null: nobody has decided yet."
    )
    step: Step | None = Field(description="An invoice's next step. Null for other documents.")
    acts: Acts | None = Field(description="Whose turn it is. It speaks of roles, not of a person.")
    problem: StoppedBy | None = Field(description="The main reason why an invoice is stopped.")


class DocumentList(BaseModel):
    items: list[ListedDocument]
    next_cursor: str | None = Field(
        description="Send it back as `cursor`, with the same `sort`. Null on the last page."
    )
    total: int = Field(description="How many documents there are on all pages together.")


class TypeCount(BaseModel):
    doc_type: DocumentType
    count: int


class StepCount(BaseModel):
    step: Step
    acts: Acts
    count: int


class CountsOut(BaseModel):
    all: int
    types: list[TypeCount] = Field(
        description="With the same `q` and `vendor_id`. Credit notes are only listed if there are"
        " any."
    )
    steps: list[StepCount] = Field(
        description="Of the invoices, after every filter except `acts` and `step`."
    )


class VendorOption(BaseModel):
    id: UUID
    name: str | None = Field(description="Null if no document printed a readable name.")


class VendorOptions(BaseModel):
    items: list[VendorOption]


Uploader = Annotated[Principal, Depends(require(Permission.UPLOAD_DOCUMENTS))]
Corrector = Annotated[Principal, Depends(require(Permission.WORK_CASES))]
can_read = Depends(require(Permission.READ_RECORDS))


def ingest_key(document: Document) -> str:
    """Choosing the type starts a second job, because a finished one can't run again."""
    chosen = f":{document.doc_type}" if document.type_chosen_at else ""
    return f"ingest:{document.id}{chosen}"


def _check_status(db: Session, document: Document) -> CheckStatus | None:
    job = runs.last_check(db, document)
    if job is None:
        return None
    return CheckStatus(job.status) if job.status in ("done", "failed") else CheckStatus.WAITING


def fail_document(db: Session, job: ClaimedJob, reason: str) -> None:
    """Runs in the transaction that fails the job (jobs.OnFailed)."""
    failed = db.scalar(
        update(Document)
        .where(Document.id == UUID(job.payload["document_id"]))
        .values(status="failed", failure_reason=reason, updated_at=func.now())
        .returning(Document.id)
        .execution_options(synchronize_session=False)
    )
    if failed is None:  # no client set, or the wrong one: Postgres raises nothing by itself
        raise LookupError("The job's document isn't visible")


# ---- Upload ----

_REFUSED = {
    "password_protected": "This PDF has a password. Remove it and upload the file again",
    "too_many_pages": f"This PDF has more than {pdf.MAX_PAGES} pages",
    "damaged_file": "This file is damaged or too complex to open. Upload a fresh copy",
    "too_many_pixels": "This picture has more than 50 megapixels. Upload a smaller one",
}

# One at a time: each opens its own process, of up to 512 MB (mizan.pdf). The rest wait here
# without a thread or a database connection, so other requests carry on.
_pdf_readers = CapacityLimiter(1)


_ENDINGS = {None: (".pdf",), "image/jpeg": (".jpg", ".jpeg"), "image/png": (".png",)}


def label(file_name: str | None, kind: str | None = None) -> str:
    """The last part of the name, without control characters. It is shown, never opened. `kind`:
    the photo's type, or None for a PDF. A name with another type's ending gets the right one."""
    last = re.split(r"[\\/]", file_name or "")[-1]
    name = "".join(c for c in last if c.isprintable()).strip()[:200]
    ours = _ENDINGS[kind]
    ending = next((e for es in _ENDINGS.values() for e in es if name.lower().endswith(e)), "")
    if not name[: len(name) - len(ending)].strip(". "):
        return f"document{ours[0]}"
    return name if ending in ("", *ours) else name + ours[0]


def _check_kind(start: bytes) -> None:
    """Looks at the content. The name and the declared type prove nothing."""
    if not (start.startswith(b"%PDF-") or pictures.media_type(start)):
        raise ApiError(415, "unsupported_file", "This file isn't a PDF, JPG or PNG")


def _save(
    db: Session, principal: Principal, doc_type: DocumentType, file_name: str, data: bytes, n: int
) -> tuple[Document, bool]:
    """The document, and whether it is new. Two uploads at once can't both insert: the second
    waits for the first one's transaction, then finds its document."""
    sha256 = hashlib.sha256(data).hexdigest()
    document = db.scalar(
        insert(Document)
        .values(
            doc_type=doc_type.value,
            sha256=sha256,
            file_name=file_name,
            byte_size=len(data),
            page_count=n,
        )
        .on_conflict_do_nothing(index_elements=[Document.org_id, Document.sha256])
        .returning(Document)
    )
    if document is None:
        known = db.scalars(select(Document).where(Document.sha256 == sha256)).one()
        if known.doc_type == "policy":
            raise ApiError(422, "policy_document", "This file is one of your policy documents")
        return known, False
    blobs.put(db, document.id, data)
    payload = {"document_id": str(document.id)}
    jobs.enqueue(db, "ingest", payload, org_id=principal.org_id, key=ingest_key(document))
    _audit(db, principal, "document.uploaded", document)
    return document, True


def _audit(
    db: Session,
    principal: Principal,
    action: str,
    document: Document,
    before: dict[str, str | None] | None = None,
) -> None:
    caller = principal.caller
    audit.record(
        db,
        action,
        entity_type="document",
        entity_id=document.id,
        org_id=principal.org_id,
        actor=caller if isinstance(caller, User) else None,
        before=before,
        after={"doc_type": document.doc_type},
    )


@router.post(
    "",
    status_code=202,
    summary="Upload a PDF or a photo",
    responses={
        200: {"model": UploadOut, "description": "This file was already uploaded"},
        **error_responses(401, 403, 413, 415, 422),
    },
)
async def upload_document(
    response: Response,
    db: Db,
    principal: Uploader,
    file: Annotated[
        UploadFile,
        File(
            description="One PDF, JPG or PNG, up to 15 MB. A PDF has at most 20 pages,"
            " a photo at most 50 megapixels."
        ),
    ],
    doc_type: Annotated[
        DocumentType, Form(description="What the document is. `credit_note` is refused for now.")
    ],
) -> UploadOut:
    """Saves the file and starts reading it. Poll `GET /documents/{id}` for the result.

    The same file is never saved twice: sending it again returns the existing document with 200.

    Refusals: 413 `too_large` · 415 `unsupported_file` · 422 `too_many_pages`, `too_many_pixels`,
    `password_protected`, `damaged_file`, `credit_note_not_supported`, `policy_document`.
    """
    if doc_type is DocumentType.CREDIT_NOTE:
        raise ApiError(422, "credit_note_not_supported", "Credit notes can't be uploaded yet")
    if file.size is None or file.size > MAX_FILE_BYTES:
        raise ApiError(413, "too_large", "This file is over 15 MB")
    _check_kind(await file.read(16))
    await to_thread.run_sync(db.commit)  # hands the connection back while we wait and read

    async with _pdf_readers:
        await file.seek(0)
        data = await file.read()
        try:
            pages = await to_thread.run_sync(pdf.count_pages, data)
        except UnreadablePdf as exc:
            raise ApiError(422, exc.code, _REFUSED[exc.code]) from None

    def save() -> UploadOut:
        document, is_new = _save(
            db, principal, doc_type, label(file.filename, pictures.media_type(data)), data, pages
        )
        result = UploadOut(
            document=DocumentOut.model_validate(document),
            already_uploaded=not is_new,
            type_mismatch=document.doc_type != doc_type,
            requested_type=doc_type,
        )
        db.commit()
        return result

    result = await to_thread.run_sync(save)
    if result.already_uploaded:
        response.status_code = 200
    return result


# ---- Find ----


def _filters(
    q: Annotated[
        str,
        StringConstraints(strip_whitespace=True, max_length=100, pattern=r"^[^\x00]*$"),
        Query(
            description="Part of the document number, of the vendor name as printed, or of the"
            " linked vendor's name, in any case"
        ),
    ] = "",
    vendor_id: Annotated[
        UUID | Literal["none"] | None,
        Query(
            description="Documents linked to this vendor, however its name is printed. `none`:"
            " documents without a link"
        ),
    ] = None,
    doc_type: DocumentType | None = None,
    status: DocumentStatus | None = None,
    outcome: Annotated[
        Outcome | None, Query(description="Only invoices whose newest result is this one")
    ] = None,
    acts: Annotated[Acts | None, Query(description="Only invoices whose turn it is")] = None,
    step: Annotated[Step | None, Query(description="Only invoices with this next step")] = None,
    problem: Annotated[
        list[StoppedBy] | None,
        Query(description="Only invoices that this stops. Several: any of them", max_length=20),
    ] = None,
    sheet: Annotated[
        Sheet | None,
        Query(
            description="Only invoices whose last decision isn't in the Google Sheet:"
            " `needs_choice` until a person chooses, `not_written` until it can be written"
        ),
    ] = None,
    order_number: Annotated[
        str | None,
        StringConstraints(strip_whitespace=True, max_length=100, pattern=r"^[^\x00]*$"),
        Query(description="Only invoices and goods receipts that name exactly this order"),
    ] = None,
    uploaded_from: Annotated[
        date | None, Query(description="Uploaded on this day or later, in Indian time")
    ] = None,
    uploaded_to: Annotated[
        date | None, Query(description="Uploaded on this day or earlier, in Indian time")
    ] = None,
    dated_from: Annotated[
        date | None,
        Query(
            description="Only invoices whose printed date is this day or later. One without a"
            " certain date is left out"
        ),
    ] = None,
    dated_to: Annotated[
        date | None, Query(description="The same, for this day or earlier")
    ] = None,
) -> Filters:
    return Filters(
        q=q, vendor_id=vendor_id, doc_type=doc_type, status=status, outcome=outcome, acts=acts,
        step=step, problems=tuple(problem or ()), sheet=sheet, order_number=order_number or None,
        uploaded_from=uploaded_from, uploaded_to=uploaded_to, dated_from=dated_from,
        dated_to=dated_to,
    )  # fmt: skip


Wanted = Annotated[Filters, Depends(_filters)]


def listed(found: Found) -> ListedDocument:
    more = ("vendor", "order_number", "total", "currency", "outcome", "decision", "step", "acts",
            "problem")  # fmt: skip
    return ListedDocument(
        **DocumentOut.model_validate(found.document).model_dump(),
        **{name: getattr(found, name) for name in more},
    )


def step_counts(by_step: Mapping[Step, int]) -> list[StepCount]:
    return [
        StepCount(step=step, acts=acts, count=by_step.get(step, 0))
        for acts, steps in STEPS_OF.items()
        for step in steps
    ]


@router.get(
    "", summary="List and search", dependencies=[can_read], responses=error_responses(401, 403, 422)
)
def list_documents(
    db: Db,
    filters: Wanted,
    sort: Annotated[
        Sort, Query(description="`vendor`: by name, A to Z, then the newest. No name comes last")
    ] = Sort.NEWEST,
    cursor: Annotated[str | None, Query(max_length=1000)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> DocumentList:
    """Search and filters work in any combination, and cover every document, not only the current
    page. 422 `invalid_cursor`: also for a cursor that belongs to another `sort`."""
    try:
        found, following = listing.page(db, filters, sort=sort, cursor=cursor, limit=limit)
    except InvalidCursor:
        raise ApiError(422, "invalid_cursor", "The cursor isn't valid") from None
    return DocumentList(
        items=[listed(each) for each in found], next_cursor=following,
        total=listing.total(db, filters),
    )  # fmt: skip


@router.get(
    "/counts",
    summary="Count what the list would show",
    dependencies=[can_read],
    responses=error_responses(401, 403, 422),
)
def count_documents(db: Db, filters: Wanted) -> CountsOut:
    """For the numbers beside the types and the steps. Each is the length of its list."""
    by_type = listing.by_type(db, filters)
    has_notes = DocumentType.CREDIT_NOTE in by_type or listing.total(
        db, Filters(doc_type=DocumentType.CREDIT_NOTE)
    )
    return CountsOut(
        all=sum(by_type.values()),
        types=[
            TypeCount(doc_type=kind, count=by_type.get(kind, 0))
            for kind in DocumentType
            if kind is not DocumentType.CREDIT_NOTE or has_notes
        ],
        steps=step_counts(listing.by_step(db, filters)),
    )


@router.get(
    "/vendors",
    summary="List the vendors that have documents",
    dependencies=[can_read],
    responses=error_responses(401, 403),
)
def list_document_vendors(db: Db) -> VendorOptions:
    """For the `vendor_id` filter: also vendors that nobody has confirmed, by name. To link a
    document, use `GET /vendors`."""
    return VendorOptions(
        items=[VendorOption(id=each, name=name) for each, name in listing.vendors(db)]
    )


# ---- Open ----


def _not_found() -> ApiError:
    """The same answer for another client's document and for one that doesn't exist."""
    return ApiError(404, "not_found", "Not found")


def find_document(db: Session, document_id: UUID) -> Document:
    document = db.scalar(
        select(Document).where(Document.id == document_id, Document.doc_type != "policy")
    )
    if document is None:
        raise _not_found()
    return document


def _private_file(content: bytes, media_type: str, **headers: str) -> Response:
    always = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}
    return Response(content, media_type=media_type, headers={**always, **headers})


def _file_response(*media_types: str) -> dict[int | str, dict[str, Any]]:
    schema = {"type": "string", "format": "binary"}
    content = {media_type: {"schema": schema} for media_type in media_types}
    return {200: {"content": content, "description": "The file"}}


@router.get(
    "/{document_id}",
    summary="Get one document",
    dependencies=[can_read],
    responses=error_responses(401, 403, 404, 422),
)
def get_document(db: Db, document_id: UUID) -> DocumentDetail:
    """With everything that was read from it. Values are strings, never JSON numbers."""
    return show_document(db, find_document(db, document_id))


def show_document(db: Session, document: Document) -> DocumentDetail:
    run = records.run_of(db, document)
    values = records.values_of(db, run.id) if run else None
    blank = records.blank_pages(db, document.id)
    made = [each.correction for each in values.everything() if each.correction] if values else []
    people = names_of(db, [*(c.corrected_by for c in made), *(page.marked_by for page in blank)])
    return DocumentDetail(
        **DocumentOut.model_validate(document).model_dump(),
        fields=[
            FieldOut(
                name=name, page=field.page, evidence=field.evidence, **_value(field, people)
            )
            for name, field in (values.header.items() if values else ())
        ],
        lines=[
            LineOut(
                kind=LineKind(row.kind), position=row.position, page=row.page,
                evidence=row.evidence,
                cells={
                    name: ValueOut(**_value(cell, people)) for name, cell in row.cells.items()
                },
            )
            for row in (values.rows if values else ())
        ],
        unreadable_pages=records.unreadable_pages(db, document.id),
        blank_pages=[
            BlankPageOut(page_no=page.page_no, by=people[page.marked_by], at=page.created_at)
            for page in blank
        ],
        scanned_pages=records.scanned_pages(db, document.id),
        turned_pages=[
            TurnedPageOut(page_no=page.page_no, degrees=page.turned)
            for page in records.turned_pages(db, document.id)
        ],
        check_status=_check_status(db, document),
        version=document.version,
    )  # fmt: skip


def names_of(db: Session, people: Iterable[UUID]) -> dict[UUID, str]:
    found = db.execute(select(User.id, User.display_name).where(User.id.in_(set(people))))
    return {user_id: name for user_id, name in found}


def _value(value: Current, people: Mapping[UUID, str]) -> dict[str, Any]:
    made = value.correction
    return {
        "raw_text": value.raw_text,
        "value": value.value,
        "confidence": value.confidence,
        "problem": value.problem,
        "needs_check": value.needs_check,
        "correction": made
        and CorrectionOut(
            action=CorrectionAction(made.action), read_value=value.read_value,
            found_on_page=made.found_on_page, reason=made.reason,
            by=people[made.corrected_by], at=made.created_at,
        ),
    }  # fmt: skip


@router.get(
    "/{document_id}/file",
    summary="Download the original file",
    dependencies=[can_read],
    response_class=Response,
    responses={
        **_file_response("application/pdf", "image/jpeg", "image/png"),
        **error_responses(401, 403, 404, 422),
    },
)
def get_file(db: Db, document_id: UUID) -> Response:
    """Exactly as it was uploaded. Also available when the document couldn't be read."""
    document = find_document(db, document_id)
    disposition = f"attachment; filename*=UTF-8''{quote(document.file_name, safe='')}"
    content = blobs.get(db, document.id)
    media_type = pictures.media_type(content) or "application/pdf"
    return _private_file(content, media_type, **{"Content-Disposition": disposition})


@router.get(
    "/{document_id}/pages/{page_no}/image",
    summary="Get a picture of one page",
    dependencies=[can_read],
    response_class=Response,
    responses={**_file_response("image/png", "image/jpeg"), **error_responses(401, 403, 404, 422)},
)
def get_page_image(
    db: Db, document_id: UUID, page_no: Annotated[int, Path(ge=1, le=pdf.MAX_PAGES)]
) -> Response:
    """The first page is 1. 404 until the page has been read."""
    image = db.scalar(
        select(DocumentPage.image).where(
            DocumentPage.document_id == document_id, DocumentPage.page_no == page_no
        )
    )
    if image is None:
        raise _not_found()
    return _private_file(image, pictures.media_type(image) or "image/png")


# ---- Retry ----


@router.post(
    "/{document_id}/retry",
    status_code=202,
    summary="Read a failed document again",
    responses=error_responses(401, 403, 404, 409, 422),
)
def retry_document(db: Db, principal: Uploader, document_id: UUID) -> DocumentOut:
    """Also for a document whose `check_status` is `failed`: then only the matching runs again, and
    its status stays. The check that failed may belong to another document of the same order. 409
    `not_failed` if neither failed, so two quick clicks give one retry."""
    document = find_document(db, document_id)
    check = runs.last_check(db, document)
    if check and jobs.retry(db, org_id=principal.org_id, key=check.idempotency_key):
        _audit(db, principal, "document.check_retried", document)
        db.commit()
        return DocumentOut.model_validate(find_document(db, document_id))
    if not jobs.retry(db, org_id=principal.org_id, key=ingest_key(document)):
        raise ApiError(409, "not_failed", "This document isn't marked as failed")
    db.refresh(document)  # a retry that has just finished may have changed it
    document.status, document.failure_reason = "uploaded", None
    document.updated_at = func.now()
    _audit(db, principal, "document.retried", document)
    db.flush()
    result = DocumentOut.model_validate(document)
    db.commit()
    return result


# ---- Choose the type ----


class TypeChoice(BaseModel):
    doc_type: DocumentType


@router.post(
    "/{document_id}/type",
    status_code=202,
    summary="Say what a document is",
    responses=error_responses(401, 403, 404, 409, 422),
)
def choose_type(
    db: Db, principal: Corrector, user: CurrentUser, document_id: UUID, body: TypeChoice
) -> DocumentOut:
    """For a document with `type_mismatch`. Only a logged-in person can choose. The document is
    then read as that type. If the uploader's type is kept, the answer we have is used.

    409 `type_not_in_question` if there is no mismatch, or someone has already chosen · 422
    `credit_note_not_supported`.
    """
    document = db.scalar(select(Document).where(Document.id == document_id).with_for_update())
    if document is None:
        raise _not_found()
    if not document.type_mismatch:
        raise ApiError(409, "type_not_in_question", "This document's type isn't in question")
    if body.doc_type is DocumentType.CREDIT_NOTE:
        raise ApiError(422, "credit_note_not_supported", "Credit notes can't be read yet")
    before = {"doc_type": document.doc_type, "detected_type": document.detected_type}
    document.doc_type = body.doc_type.value
    document.type_chosen_by = user.id
    document.type_chosen_at = document.updated_at = func.now()
    document.status, document.failure_reason = "uploaded", None
    records.new_version(document)
    db.flush()
    db.refresh(document)
    payload = {"document_id": str(document.id)}
    jobs.enqueue(db, "ingest", payload, org_id=principal.org_id, key=ingest_key(document))
    _audit(db, principal, "document.type_chosen", document, before)
    result = DocumentOut.model_validate(document)
    db.commit()
    return result
