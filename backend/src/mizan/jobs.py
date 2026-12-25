"""The job queue: one Postgres table (docs/ARCHITECTURE.md §2.2).

A job can run more than once (for example, if a worker dies just before marking it done), so
every handler must be safe to run twice.
"""

import json
import random
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta
from typing import Any
from uuid import UUID

import psycopg
import structlog
from sqlalchemy import Engine, func, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from sqlalchemy.orm import Session

from mizan.logging import stack_of
from mizan.models import ErrorEvent, Job

log = structlog.get_logger(__name__)

DEFAULT_LEASE = timedelta(minutes=5)
MAX_BACKOFF_SECONDS = 300
CRASH_MESSAGE = "worker crashed or timed out on final attempt"


class TransientError(Exception):
    """A failure that may go away by itself, such as a timeout, 429 or 5xx. The job is retried."""


class UnknownJobType(Exception):
    """No handler is registered for the job's type."""


@dataclass(frozen=True)
class ClaimedJob:
    """One attempt at a job. The attempt number proves that this worker still holds the job."""

    id: UUID
    org_id: UUID
    type: str
    payload: dict[str, Any]
    attempts: int
    max_attempts: int
    correlation_id: str | None


def enqueue(
    db: Session, job_type: str, payload: Mapping[str, Any], *, org_id: UUID, key: str
) -> bool:
    """Add a job to the caller's transaction. Returns False if this client already used the key."""
    statement = (
        insert(Job)
        .values(
            org_id=org_id,
            type=job_type,
            payload=dict(payload),
            idempotency_key=key,
            correlation_id=structlog.contextvars.get_contextvars().get("request_id"),
        )
        .on_conflict_do_nothing(index_elements=[Job.org_id, Job.idempotency_key])
        .returning(Job.id)
    )
    return db.scalar(statement) is not None


# Without this, a document that crashes the worker would be claimed again forever.
_FAIL_EXHAUSTED = text("""
    UPDATE jobs
    SET status = 'failed', last_error = :message, locked_until = NULL, updated_at = now()
    WHERE id IN (SELECT id FROM jobs
                 WHERE status = 'running' AND locked_until < now() AND attempts >= max_attempts
                 FOR UPDATE SKIP LOCKED)
    RETURNING id, org_id, type, attempts, correlation_id
""")

# SKIP LOCKED makes a second worker pass over a row that another is claiming, not wait for it.
_CLAIM = text("""
    UPDATE jobs
    SET status = 'running', attempts = attempts + 1, updated_at = now(),
        locked_until = now() + make_interval(
            secs => coalesce((CAST(:leases AS jsonb) ->> type)::float, :default_lease))
    WHERE id = (SELECT id FROM jobs
                WHERE (status = 'queued' AND run_after <= now())
                   OR (status = 'running' AND locked_until < now()  -- its worker died
                       AND attempts < max_attempts)
                ORDER BY run_after, created_at, id
                FOR UPDATE SKIP LOCKED LIMIT 1)
    RETURNING id, org_id, type, payload, attempts, max_attempts, correlation_id
""")


def claim(engine: Engine, leases: Mapping[str, timedelta]) -> ClaimedJob | None:
    """Take the next job, after failing any whose worker died on the last allowed attempt.

    Commits before returning, so a crash can't undo the attempt count.
    """
    seconds = {job_type: lease.total_seconds() for job_type, lease in leases.items()}
    with Session(engine) as db, db.begin():
        exhausted = db.execute(_FAIL_EXHAUSTED, {"message": CRASH_MESSAGE}).all()
        for dead in exhausted:
            _save_error(
                db, dead.org_id, dead.type, dead.correlation_id, "unhandled", "WorkerCrashed"
            )
        row = db.execute(
            _CLAIM,
            {"leases": json.dumps(seconds), "default_lease": DEFAULT_LEASE.total_seconds()},
        ).one_or_none()
    for dead in exhausted:
        log.error(
            "job_failed",
            request_id=dead.correlation_id,
            job_id=str(dead.id),
            job_type=dead.type,
            attempt=dead.attempts,
            error_type="WorkerCrashed",
        )
    return ClaimedJob(**row._mapping) if row else None


def complete(db: Session, job: ClaimedJob) -> bool:
    """Mark the job done in the handler's transaction. False means the job is no longer ours."""
    return _update_if_ours(db, job, status="done", last_error=None)


def record_failure(engine: Engine, job: ClaimedJob, exc: Exception) -> None:
    """Retry the job later if that could help; otherwise mark it failed."""
    error_type = type(exc).__name__
    stack = stack_of(exc.__traceback__)
    retry = is_transient(exc) and job.attempts < job.max_attempts
    with Session(engine) as db, db.begin():
        if retry:
            run_after = func.now() + backoff(job.attempts)
            ours = _update_if_ours(
                db, job, status="queued", run_after=run_after, last_error=error_type
            )
        else:
            ours = _update_if_ours(db, job, status="failed", last_error=error_type)
            if ours:
                category = "database" if isinstance(exc, SQLAlchemyError) else "unhandled"
                location = stack[-1] if stack else None
                _save_error(
                    db, job.org_id, job.type, job.correlation_id, category, error_type, location
                )
    # Not log.exception: an exception's message can quote document text.
    event = "job_lost" if not ours else "job_retry" if retry else "job_failed"
    log.warning(event, error_type=error_type, code_path=stack[-15:])


def is_transient(exc: Exception) -> bool:
    if isinstance(exc, TransientError):
        return True
    if not isinstance(exc, OperationalError):
        return False
    sqlstate = exc.orig.sqlstate if isinstance(exc.orig, psycopg.Error) else None
    # No code: the connection failed. 08 and 57P: connection lost or server restarting.
    # 40001 and 40P01: Postgres cancelled one of two clashing transactions.
    return sqlstate is None or sqlstate.startswith(("08", "57P")) or sqlstate in ("40001", "40P01")


def backoff(attempts: int) -> timedelta:
    """1, 2, 4... seconds, capped, plus up to a second so that jobs don't all retry at once."""
    jitter = random.uniform(0, 1)  # noqa: S311 - not used for security
    return timedelta(seconds=min(2 ** (attempts - 1), MAX_BACKOFF_SECONDS) + jitter)


def _update_if_ours(db: Session, job: ClaimedJob, **values: Any) -> bool:
    """Change the job only if no other worker has taken it, or failed it, since we claimed it."""
    statement = (
        update(Job)
        .where(Job.id == job.id, Job.status == "running", Job.attempts == job.attempts)
        .values(locked_until=None, updated_at=func.now(), **values)
        .returning(Job.id)
        .execution_options(synchronize_session=False)
    )
    return db.scalar(statement) is not None


def _save_error(
    db: Session,
    org_id: UUID,
    job_type: str,
    correlation_id: str | None,
    category: str,
    error_type: str,
    location: str | None = None,
) -> None:
    # Not db.add(): it would read the new row back, which isn't allowed when no client is set.
    # In claim() that error would undo the claim, and no client's jobs would run again.
    db.execute(
        insert(ErrorEvent)
        .inline()
        .values(
            org_id=org_id,
            source="worker",
            category=category,
            error_type=error_type,
            location=location,
            route=f"job:{job_type}",
            request_id=correlation_id,
        )
    )
