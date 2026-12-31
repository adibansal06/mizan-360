"""The worker process: claims jobs and runs their handlers, one at a time.

Run with: python -m mizan.worker
"""

import signal
import time
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from datetime import timedelta
from functools import partial

import structlog
from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from mizan import jobs, policies, sync
from mizan.ai import Ai, ai_from
from mizan.ask import job as asking
from mizan.config import (
    AiSettings,
    EmailSettings,
    EmbeddingSettings,
    GoogleSettings,
    get_settings,
)
from mizan.db import UnsafeDatabaseRole, check_database_role, make_engine, scope_to_org
from mizan.documents import fail_document
from mizan.emails import draft, sending
from mizan.embeddings import Embedder, embedder_from
from mizan.google import Google
from mizan.ingest import LEASE, ingest
from mizan.investigation import job as investigation
from mizan.jobs import ClaimedJob, OnFailed, UnknownJobType
from mizan.logging import configure_logging
from mizan.reconciliation.runs import check_invoices, check_old_results

log = structlog.get_logger(__name__)

IDLE_SECONDS = 1

# Must be safe to run twice. What it saves through the session is committed together with "done".
# Make slow outbound calls before the first query, so they don't hold a transaction open.
Handler = Callable[[Session, ClaimedJob], None]


@dataclass(frozen=True)
class JobType:
    handler: Handler
    lease: timedelta  # longer than the job can possibly take, or a second worker will start it
    on_failed: OnFailed | None = None  # marks the job's document as failed too


def job_types(
    ai: Ai, google: Google | None = None, embedder: Embedder | None = None,
    allowed: Collection[str] = (),
) -> dict[str, JobType]:  # fmt: skip
    """Every job type is listed here. Without `google` or `embedder`, none is set up. `allowed`: the
    addresses that an email may go to."""
    google = google or Google(GoogleSettings.model_construct())
    return {
        "ingest": JobType(partial(ingest, ai=ai), LEASE, fail_document),
        # Marks nothing if it fails: the document was read, and says that its check failed.
        "reconcile": JobType(check_invoices, jobs.DEFAULT_LEASE),
        sync.JOB: JobType(partial(sync.write_back, google=google), sync.LEASE, sync.give_up),
        policies.JOB: JobType(
            partial(policies.embed_sections, embedder=embedder or Embedder()),
            jobs.DEFAULT_LEASE,
            policies.try_again_later,
        ),
        investigation.JOB: JobType(
            partial(investigation.investigate, ai=ai, embedder=embedder or Embedder()),
            investigation.LEASE,
            investigation.give_up,
        ),
        asking.JOB: JobType(
            partial(asking.answer, ai=ai, embedder=embedder or Embedder()),
            asking.LEASE,
            asking.give_up,
        ),
        draft.JOB: JobType(partial(draft.draft, ai=ai), draft.LEASE, draft.give_up),
        sending.JOB: JobType(
            partial(sending.send, google=google, allowed=allowed), sending.LEASE, sending.give_up
        ),
    }


class StopSignal:
    """Set by Ctrl+C or SIGTERM. The worker finishes its current job, then exits."""

    requested = False

    def request(self, *_: object) -> None:
        self.requested = True


def run_once(engine: Engine, job_types: Mapping[str, JobType]) -> bool:
    """Claim and run one job. Returns False if there was nothing to do."""
    hooks = {name: t.on_failed for name, t in job_types.items() if t.on_failed}
    job = jobs.claim(engine, {name: t.lease for name, t in job_types.items()}, hooks)
    if job is None:
        return False
    with structlog.contextvars.bound_contextvars(
        request_id=job.correlation_id, job_id=str(job.id), job_type=job.type, attempt=job.attempts
    ):
        try:
            _run(engine, job, job_types)
        except Exception as exc:
            try:
                jobs.record_failure(engine, job, exc, hooks.get(job.type))
            except Exception as unsaved:  # the job's lease will run out, and it is handled then
                log.error("job_not_failed", error_type=type(unsaved).__name__)
    return True


def _run(engine: Engine, job: ClaimedJob, job_types: Mapping[str, JobType]) -> None:
    if job.type not in job_types:
        raise UnknownJobType
    with Session(engine) as db:
        scope_to_org(db, job.org_id)
        job_types[job.type].handler(db, job)
        if jobs.complete(db, job):
            db.commit()
            log.info("job_done")
        else:  # our lease ran out and the job moved on; leaving the block undoes our work
            log.warning("job_lost")


def run_forever(
    engine: Engine,
    job_types: Mapping[str, JobType],
    stop: StopSignal,
    sleep: Callable[[float], None] = time.sleep,
    on_start: Callable[[Engine], object] = lambda _: None,
) -> None:
    role_checked = False
    while not stop.requested:
        try:
            if not role_checked:  # claim nothing until the database has answered this
                check_database_role(engine)
                on_start(engine)
                role_checked = True
            worked = run_once(engine, job_types)
        except SQLAlchemyError:  # the database is down; an unfinished job's lease will expire
            log.exception("worker_database_error")
            worked = False
        if not worked:
            sleep(IDLE_SECONDS)


def _after_an_update(engine: Engine) -> None:
    if queued := check_old_results(engine):
        log.info("old_results_queued", count=queued)
    if queued := policies.retry_failed(engine):
        log.info("embeddings_queued", count=queued)


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    stop = StopSignal()
    signal.signal(signal.SIGINT, stop.request)
    signal.signal(signal.SIGTERM, stop.request)
    engine = make_engine(settings)
    ai = ai_from(AiSettings(), settings.mizan_fault)
    google = Google(GoogleSettings(), settings.mizan_fault)
    allowed = EmailSettings().allowed
    embedder = embedder_from(EmbeddingSettings(), settings.mizan_fault)
    types = job_types(ai, google, embedder, allowed)
    log.info(
        "worker_started", job_types=sorted(types), ai=ai.provider is not None, model=ai.model,
        planned_fault=settings.mizan_fault, google=google.is_set_up,
        allowed_recipients=len(allowed),
    )  # fmt: skip
    try:
        run_forever(engine, types, stop, on_start=_after_an_update)
    except UnsafeDatabaseRole as exc:
        raise SystemExit(str(exc)) from None
    finally:
        engine.dispose()
    log.info("worker_stopped")


if __name__ == "__main__":
    main()
