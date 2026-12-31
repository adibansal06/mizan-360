"""The job queue: one Postgres table (docs/ARCHITECTURE.md §2.2).

A job can run more than once (for example, if a worker dies just before marking it done), so
every handler must be safe to run twice.
"""

import json
import random
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import timedelta
from typing import Any
from uuid import UUID

import psycopg
import structlog
from sqlalchemy import Engine, func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from sqlalchemy.orm import Session

from mizan.db import scope_to_org
from mizan.logging import stack_of
from mizan.models import ErrorEvent, Job

log = structlog.get_logger(__name__)

DEFAULT_LEASE = timedelta(minutes=5)
MAX_ATTEMPTS = 5  # the normal limit; also the column's default
MAX_BACKOFF_SECONDS = 300
CRASH_MESSAGE = "worker crashed or timed out on final attempt"


class TransientError(Exception):
    """A failure that may go away by itself, such as a timeout, 429 or 5xx. The job is retried.
    The reason is what the document gets if the last attempt fails too. With a reason of its own
    the failure is expected, and adds no error_events row."""

    def __init__(self, reason: str = "internal_error") -> None:
        super().__init__(reason)
        self.reason = reason


class JobLost(Exception):
    """Another worker has taken this job, or failed it. Nothing more may be saved."""


class JobFailed(Exception):
    """An expected failure that trying again won't fix, such as a scan without text. The reason is
    a fixed code of ours. It isn't a fault in Mizan, so it adds no error_events row."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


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


# Called when a job ends as failed, with a fixed reason code and in the same transaction, to mark
# what the job was working on. The session belongs to the job's client. It must raise if it finds
# nothing to mark, because row-level security hides a wrong client's rows without an error.
OnFailed = Callable[[Session, ClaimedJob, str], None]


def enqueue(
    db: Session, job_type: str, payload: Mapping[str, Any], *, org_id: UUID, key: str,
    max_attempts: int = MAX_ATTEMPTS,
) -> bool:  # fmt: skip
    """Add a job to the caller's transaction. Returns False if this client already used the key."""
    statement = (
        insert(Job)
        .values(
            org_id=org_id,
            type=job_type,
            payload=dict(payload),
            idempotency_key=key,
            max_attempts=max_attempts,
            correlation_id=structlog.contextvars.get_contextvars().get("request_id"),
        )
        .on_conflict_do_nothing(index_elements=[Job.org_id, Job.idempotency_key])
        .returning(Job.id)
    )
    return db.scalar(statement) is not None


def retry(db: Session, *, org_id: UUID, key: str, wait: timedelta = timedelta(0)) -> bool:
    """Put a failed job back in the queue, in the caller's transaction. False: it isn't failed.

    Attempts are never reset, because the late-worker check relies on numbers not repeating.
    A second click waits for the first one's transaction, then finds nothing to do.
    """
    statement = (
        update(Job)
        .where(Job.org_id == org_id, Job.idempotency_key == key, Job.status == "failed")
        .values(
            status="queued",
            max_attempts=Job.attempts + MAX_ATTEMPTS,
            run_after=func.now() + wait,
            last_error=None,
            correlation_id=structlog.contextvars.get_contextvars().get("request_id"),
            updated_at=func.now(),
        )
        .returning(Job.id)
        .execution_options(synchronize_session=False)
    )
    return db.scalar(statement) is not None


# Jobs whose worker died on the last allowed attempt. Without this, a document that crashes the
# worker would be claimed again forever.
_CRASHED = text("""
    SELECT id, org_id, type, payload, attempts, max_attempts, correlation_id FROM jobs
    WHERE status = 'running' AND locked_until < now() AND attempts >= max_attempts
""")

_FAIL_CRASHED = text("""
    UPDATE jobs
    SET status = 'failed', last_error = :message, locked_until = NULL, updated_at = now()
    WHERE id = (SELECT id FROM jobs
                WHERE id = :id AND status = 'running' AND locked_until < now()
                  AND attempts >= max_attempts
                FOR UPDATE SKIP LOCKED)
    RETURNING id
""")

_LOOK_AGAIN_LATER = text("""
    UPDATE jobs SET locked_until = now() + :wait
    WHERE id = :id AND status = 'running' AND attempts = :attempts
""")

# A person waits in front of the screen for these, so they go before other jobs that are due.
FIRST = "ask"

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
                ORDER BY (type = :first) DESC, run_after, created_at, id
                FOR UPDATE SKIP LOCKED LIMIT 1)
    RETURNING id, org_id, type, payload, attempts, max_attempts, correlation_id
""")


def claim(
    engine: Engine,
    leases: Mapping[str, timedelta],
    on_failed: Mapping[str, OnFailed] | None = None,
) -> ClaimedJob | None:
    """Take the next job, after failing any whose worker died on the last allowed attempt.

    Commits before returning, so a crash can't undo the attempt count.
    """
    _fail_crashed_jobs(engine, on_failed or {})
    seconds = {job_type: lease.total_seconds() for job_type, lease in leases.items()}
    with Session(engine) as db, db.begin():
        row = db.execute(
            _CLAIM,
            {
                "leases": json.dumps(seconds),
                "default_lease": DEFAULT_LEASE.total_seconds(),
                "first": FIRST,
            },
        ).one_or_none()
    return ClaimedJob(**row._mapping) if row else None


def _fail_crashed_jobs(engine: Engine, on_failed: Mapping[str, OnFailed]) -> None:
    with Session(engine) as db:
        crashed = [ClaimedJob(**row._mapping) for row in db.execute(_CRASHED)]
    for job in crashed:
        details = {
            "request_id": job.correlation_id,
            "job_id": str(job.id),
            "job_type": job.type,
            "attempt": job.attempts,
        }
        try:
            failed = _fail_crashed_job(engine, job, on_failed.get(job.type))
        except Exception as exc:  # whatever is wrong with this one, other clients' jobs must run
            error_type, stack = type(exc).__name__, stack_of(exc.__traceback__)
            log.error("job_not_failed", **details, error_type=error_type, code_path=stack[-15:])
            with engine.begin() as conn:
                conn.execute(
                    _LOOK_AGAIN_LATER,
                    {"id": job.id, "attempts": job.attempts, "wait": DEFAULT_LEASE},
                )
        else:
            if failed:
                log.error("job_failed", **details, error_type="WorkerCrashed")


def _fail_crashed_job(engine: Engine, job: ClaimedJob, on_failed: OnFailed | None) -> bool:
    """The job, its document and the error row together, as the job's client."""
    with Session(engine) as db:
        scope_to_org(db, job.org_id)
        if db.scalar(_FAIL_CRASHED, {"id": job.id, "message": CRASH_MESSAGE}) is None:
            return False  # another worker got there first
        _save_error(db, job, "unhandled", "WorkerCrashed")
        if on_failed:
            on_failed(db, job, "worker_crashed")
        db.commit()
    return True


def hold(db: Session, job: ClaimedJob) -> None:
    """Raises JobLost unless this worker still has the job. Call it in the transaction that saves
    the result of a slow step: until that ends, nobody can take the job."""
    ours = select(Job.id).where(
        Job.id == job.id, Job.status == "running", Job.attempts == job.attempts
    )
    if db.scalar(ours.with_for_update()) is None:
        raise JobLost


def renew(db: Session, job: ClaimedJob, lease: timedelta) -> None:
    """For a job of many slow steps, before each one: the lease starts again, so it only has to be
    longer than one step. Raises JobLost if another worker has the job."""
    renewed = (
        update(Job)
        .where(Job.id == job.id, Job.status == "running", Job.attempts == job.attempts)
        .values(locked_until=func.now() + lease)
        .returning(Job.id)
        .execution_options(synchronize_session=False)
    )
    if db.scalar(renewed) is None:
        raise JobLost


def complete(db: Session, job: ClaimedJob) -> bool:
    """Mark the job done in the handler's transaction. False means the job is no longer ours."""
    return _update_if_ours(db, job, status="done", last_error=None)


def record_failure(
    engine: Engine, job: ClaimedJob, exc: Exception, on_failed: OnFailed | None = None
) -> None:
    """Retry the job later if that could help; otherwise mark it, and its document, failed."""
    error_type = type(exc).__name__
    stack = stack_of(exc.__traceback__)
    retrying = is_transient(exc) and job.attempts < job.max_attempts
    with Session(engine) as db:
        scope_to_org(db, job.org_id)
        if retrying:
            run_after = func.now() + backoff(_tries_since_retry(job))
            ours = _update_if_ours(
                db, job, status="queued", run_after=run_after, last_error=error_type
            )
        else:
            reason = "internal_error"
            if isinstance(exc, JobFailed | TransientError):
                reason = exc.reason
            expected = reason != "internal_error"
            ours = _update_if_ours(
                db, job, status="failed", last_error=reason if expected else error_type
            )
            if ours and not expected:
                category = "database" if isinstance(exc, SQLAlchemyError) else "unhandled"
                _save_error(db, job, category, error_type, stack[-1] if stack else None)
            if ours and on_failed:
                on_failed(db, job, reason)
        db.commit()
    # Not log.exception: an exception's message can quote document text.
    event = "job_lost" if not ours else "job_retry" if retrying else "job_failed"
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


def _tries_since_retry(job: ClaimedJob) -> int:
    """Without the attempts before the last Retry: retry() adds the normal limit to them."""
    return job.attempts - max(0, job.max_attempts - MAX_ATTEMPTS)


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
    db: Session, job: ClaimedJob, category: str, error_type: str, location: str | None = None
) -> None:
    # insert().inline(), as for every error row: see ErrorEvent.
    db.execute(
        insert(ErrorEvent)
        .inline()
        .values(
            org_id=job.org_id,
            source="worker",
            category=category,
            error_type=error_type,
            location=location,
            route=f"job:{job.type}",
            request_id=job.correlation_id,
        )
    )
