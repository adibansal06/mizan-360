"""Ask for an explanation of an invoice's result, and read it. The AI explains. It decides nothing,
and nothing here changes the result, the case or a decision."""

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from mizan import audit, jobs
from mizan.auth import Principal, require
from mizan.db import Db
from mizan.documents import UPLOAD_PATH, find_document
from mizan.errors import ApiError, error_responses
from mizan.investigation.check import Checked
from mizan.investigation.evidence import Pack
from mizan.investigation.job import JOB, ExplanationError, ExplanationState, job_key
from mizan.models import Investigation, Invoice, User
from mizan.policy import Permission
from mizan.reconciliation import runs

router = APIRouter(prefix=UPLOAD_PATH, tags=["results"])

Asker = Annotated[Principal, Depends(require(Permission.RUN_INVESTIGATION))]
Reader = Annotated[Principal, Depends(require(Permission.READ_RECORDS))]


class InvestigationOut(BaseModel):
    id: UUID
    run_id: UUID = Field(description="The result that it explains.")
    state: ExplanationState = Field(
        description="`insufficient_evidence`: nothing to explain it with, so the AI wasn't asked."
        " `unusable`: the check left out every fact that the AI gave."
    )
    error: ExplanationError | None = Field(description="Only for `failed`.")
    out_of_date: bool = Field(description="There is a newer result. This isn't about it.")
    evidence: Pack | None = Field(
        description="Collected by code. It can be there before the AI has answered, and after it"
        " failed. `keyword_only`: the policies were searched by words, not by meaning."
    )
    answer: Checked | None = Field(
        description="Written by AI, and checked against the evidence by code. `left_out` holds"
        " what the check refused: never show it as a fact."
    )
    model: str | None
    prompt_version: str | None
    asked_by: str | None = Field(description="Null: a client app.")
    asked_at: datetime
    finished_at: datetime | None


def _invoice(db: Session, document_id: UUID) -> Invoice | None:
    document = find_document(db, document_id)
    if document.doc_type != "invoice":
        raise ApiError(404, "not_an_invoice", "Only an invoice has a result")
    return db.scalar(select(Invoice).where(Invoice.document_id == document.id))


def _show(db: Session, row: Investigation) -> InvestigationOut:
    newest = runs.current(db, row.invoice_id)
    return InvestigationOut(
        id=row.id, run_id=row.run_id, state=ExplanationState(row.state),
        error=ExplanationError(row.error) if row.error else None,
        out_of_date=newest is None or newest.id != row.run_id,
        evidence=Pack.model_validate(row.evidence) if row.evidence else None,
        answer=Checked.model_validate(row.checked) if row.checked else None,
        model=row.model, prompt_version=row.prompt_version,
        asked_by=db.scalar(select(User.display_name).where(User.id == row.asked_by)),
        asked_at=row.asked_at, finished_at=row.finished_at,
    )  # fmt: skip


@router.get(
    "/{document_id}/investigation",
    summary="Read the newest explanation of an invoice's result",
    responses=error_responses(401, 403, 404, 422),
)
def get_investigation(db: Db, principal: Reader, document_id: UUID) -> InvestigationOut | None:
    """Null: nobody has asked for one. 404 `not_an_invoice` for other documents."""
    invoice = _invoice(db, document_id)
    if invoice is None:
        return None
    row = db.scalar(
        select(Investigation)
        .where(Investigation.invoice_id == invoice.id)
        .order_by(Investigation.asked_at.desc(), Investigation.id)
        .limit(1)
    )
    return _show(db, row) if row else None


@router.post(
    "/{document_id}/investigation",
    status_code=202,
    summary="Ask for an explanation of an invoice's result",
    responses=error_responses(401, 403, 404, 409, 422),
)
def ask_for_investigation(db: Db, principal: Asker, document_id: UUID) -> InvestigationOut:
    """The worker writes it. Read it with GET until `state` isn't `waiting`. Asking again for the
    same result gives the same explanation, unless it failed or had nothing to show: then it is
    tried again.

    409: `not_checked_yet` · `check_waiting` (a document of this order has changed, so a new result
    is on its way) · `nothing_to_explain` (the result has no reasons).
    """
    invoice = _invoice(db, document_id)
    run = runs.current(db, invoice.id) if invoice else None
    if invoice is None or run is None:
        raise ApiError(409, "not_checked_yet", "This invoice hasn't been checked yet")
    last = runs.last_check(db, find_document(db, document_id))
    if last is not None and last.status in ("queued", "running"):
        raise ApiError(
            409, "check_waiting",
            "Something on this order has changed, and the invoice is being checked again. Wait for"
            " the new result",
        )  # fmt: skip
    if not runs.reasons_of(db, run.id):
        raise ApiError(409, "nothing_to_explain", "There is nothing to explain")

    person = principal.caller if isinstance(principal.caller, User) else None
    asked_by = person.id if person else None
    db.execute(
        insert(Investigation)
        .values(
            invoice_id=invoice.id, run_id=run.id, state=ExplanationState.WAITING, asked_by=asked_by
        )
        .on_conflict_do_nothing(index_elements=["org_id", "run_id"])
    )
    # A second click waits here for the first one, and then finds its job.
    row = db.scalars(
        select(Investigation).where(Investigation.run_id == run.id).with_for_update()
    ).one()
    if row.state not in (ExplanationState.WAITING, ExplanationState.DONE):
        row.attempt += 1
        row.state, row.asked_by, row.asked_at = ExplanationState.WAITING, asked_by, func.now()
        row.error = row.evidence = row.answer = row.checked = row.finished_at = None
        row.keyword_only, row.model, row.prompt_version = False, None, None
        db.flush()
        db.refresh(row)
    payload = {"investigation_id": str(row.id), "attempt": row.attempt}
    if row.state == ExplanationState.WAITING and jobs.enqueue(
        db, JOB, payload, org_id=principal.org_id, key=job_key(row)
    ):
        audit.record(
            db, "investigation.asked", entity_type="invoice", entity_id=invoice.id,
            org_id=principal.org_id, actor=person,
            after={"investigation_id": str(row.id), "run_id": str(run.id), "attempt": row.attempt},
        )  # fmt: skip
    shown = _show(db, row)
    db.commit()
    return shown
