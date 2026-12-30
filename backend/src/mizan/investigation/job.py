"""The job behind "Explain this result". It writes to `investigations` and the call logs, and to
nothing else: not to the result, the case, the decisions, the tracker or the vendor."""

from datetime import timedelta
from enum import StrEnum
from uuid import UUID

import structlog
from sqlalchemy import Engine, func, update
from sqlalchemy.orm import Session

from mizan import jobs
from mizan.ai import Ai
from mizan.embeddings import Embedder
from mizan.external import CallFailed
from mizan.investigation import evidence
from mizan.investigation.ask import PURPOSE, SchemaFailed, ask, prompt_version
from mizan.investigation.check import check
from mizan.investigation.evidence import Pack, ResultChanged
from mizan.jobs import ClaimedJob, JobFailed
from mizan.llm_calls import BudgetExceeded, CallLedger
from mizan.models import Investigation, Invoice, ReconciliationRun
from mizan.reconciliation import runs
from mizan.search import search

log = structlog.get_logger(__name__)

JOB = "investigate"
LEASE = timedelta(minutes=10)  # a search for each topic, and two calls to the AI


class ExplanationState(StrEnum):
    WAITING = "waiting"  # or running
    DONE = "done"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"  # the AI wasn't asked
    UNUSABLE = "unusable"  # no fact of the AI's was left after the check
    FAILED = "failed"


class ExplanationError(StrEnum):
    AI_UNAVAILABLE = "ai_unavailable"
    AI_NOT_CONFIGURED = "ai_not_configured"
    BUDGET_EXCEEDED = "budget_exceeded"
    SCHEMA = "schema"  # two answers in a row broke the form
    RESULT_CHANGED = "result_changed"
    WORKER_CRASHED = "worker_crashed"
    INTERNAL_ERROR = "internal_error"


def job_key(investigation: Investigation) -> str:
    return f"{JOB}:{investigation.id}:{investigation.attempt}"


def investigate(db: Session, job: ClaimedJob, *, ai: Ai, embedder: Embedder) -> None:
    row = db.get_one(Investigation, UUID(job.payload["investigation_id"]))
    if row.attempt != job.payload["attempt"] or row.state != ExplanationState.WAITING:
        return
    invoice, run = db.get_one(Invoice, row.invoice_id), db.get_one(ReconciliationRun, row.run_id)
    last = runs.current(db, invoice.id)
    if last is None or last.id != run.id:
        raise JobFailed(ExplanationError.RESULT_CHANGED)
    document_id = invoice.document_id
    if row.evidence is None:
        pack = _collect(db, job, invoice, run, embedder)
        jobs.hold(db, job)
        row.evidence, row.keyword_only = pack.model_dump(mode="json"), pack.keyword_only
        if not pack.is_usable:
            row.state, row.finished_at = ExplanationState.INSUFFICIENT_EVIDENCE, func.now()
            return
    else:  # an earlier attempt of this job got this far
        pack = Pack.model_validate(row.evidence)
    # Saved now, so that the page has it even if the AI fails.
    db.commit()

    if ai.provider is None or ai.model is None:
        raise JobFailed(ExplanationError.AI_NOT_CONFIGURED)
    ledger = CallLedger(_engine(db), job.org_id, document_id, ai, PURPOSE, prompt_version())
    try:
        answer = ask(ai, ledger, pack)
    except BudgetExceeded:
        raise JobFailed(ExplanationError.BUDGET_EXCEEDED) from None
    except SchemaFailed:
        raise JobFailed(ExplanationError.SCHEMA) from None
    except CallFailed as exc:
        if exc.kind == "not_authorised":
            raise JobFailed(ExplanationError.AI_NOT_CONFIGURED) from None
        if exc.kind == "daily_limit":  # the queue would give up long before it ends
            raise JobFailed(ExplanationError.AI_UNAVAILABLE) from None
        raise
    checked = check(answer, pack)

    jobs.hold(db, job)
    row.answer, row.checked = answer.model_dump(mode="json"), checked.model_dump(mode="json")
    row.model, row.prompt_version = ai.model, prompt_version()
    row.state = ExplanationState.DONE if checked.facts else ExplanationState.UNUSABLE
    row.finished_at = func.now()
    log.info(
        "investigation", state=row.state, facts=len(checked.facts),
        left_out=[because.code for claim in checked.left_out for because in claim.because],
    )  # fmt: skip


def _engine(db: Session) -> Engine:
    engine = db.get_bind()
    assert isinstance(engine, Engine)  # noqa: S101 - narrows the type for mypy
    return engine


def _collect(
    db: Session, job: ClaimedJob, invoice: Invoice, run: ReconciliationRun, embedder: Embedder
) -> Pack:
    try:
        draft = evidence.gather(db, invoice, run)
    except ResultChanged:
        raise JobFailed(ExplanationError.RESULT_CHANGED) from None
    engine = _engine(db)
    db.commit()  # the search may wait for the embedding service
    return evidence.with_policies(
        draft,
        lambda question, vendor_id, on: search(
            engine, job.org_id, embedder, question, vendor_id=vendor_id, on=on
        ),
    )


def give_up(db: Session, job: ClaimedJob, reason: str) -> None:
    """The job ended as failed. The page shows it, with Retry."""
    known = reason if reason in set(ExplanationError) else ExplanationError.INTERNAL_ERROR
    marked = db.scalar(
        update(Investigation)
        .where(
            Investigation.id == UUID(job.payload["investigation_id"]),
            Investigation.attempt == job.payload["attempt"],
        )
        .values(state=ExplanationState.FAILED, error=known, finished_at=func.now())
        .returning(Investigation.id)
    )
    if marked is None:
        raise LookupError("no investigation to mark as failed")
