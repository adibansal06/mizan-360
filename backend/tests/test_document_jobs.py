"""A job that fails takes its document with it, and can be retried (ARCHITECTURE §2.2, G6).

Runs as mizan_app: `documents` has row-level security, so an UPDATE with no client set would
change nothing and raise nothing.
"""

import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from mizan import jobs, worker
from mizan.db import scope_to_org
from mizan.documents import FailureReason, fail_document
from mizan.jobs import ClaimedJob, JobFailed, TransientError
from mizan.models import Document, Job
from mizan.worker import Handler, JobType
from tests.conftest import TEST_ORG
from tests.test_isolation import org_a, org_b  # noqa: F401 - fixtures
from tests.test_jobs import CRASH_MESSAGE, expire_lock, get_errors, get_job

LEASE = timedelta(minutes=5)


class Crash(BaseException):
    """Stops the worker dead, like a killed process."""


def types(handler: Handler, on_failed: jobs.OnFailed = fail_document) -> dict[str, JobType]:
    return {"ingest": JobType(handler, LEASE, on_failed)}


def raises(error: BaseException) -> Handler:
    def handler(db: Session, job: ClaimedJob) -> None:
        raise error

    return handler


def add_document(engine: Engine, org_id: UUID = TEST_ORG, max_attempts: int = 5) -> UUID:
    """A document that is being processed, with its job in the queue."""
    with Session(engine) as db, db.begin():
        scope_to_org(db, org_id)
        document = Document(
            doc_type="invoice",
            status="processing",
            sha256=uuid4().hex * 2,
            file_name="x.pdf",
            byte_size=1,
            page_count=1,
        )
        db.add(document)
        db.flush()
        key = f"ingest:{document.id}"
        jobs.enqueue(db, "ingest", {"document_id": str(document.id)}, org_id=org_id, key=key)
        db.execute(
            text("UPDATE jobs SET max_attempts = :n WHERE idempotency_key = :key"),
            {"n": max_attempts, "key": key},
        )
        return document.id


def job_of(engine: Engine, document_id: UUID) -> Job:
    with Session(engine) as db:
        found = db.scalar(
            text("SELECT id FROM jobs WHERE idempotency_key = :key"),
            {"key": f"ingest:{document_id}"},
        )
    return get_job(engine, found)


def state(engine: Engine, document_id: UUID, org_id: UUID = TEST_ORG) -> tuple[str, str | None]:
    with Session(engine) as db:
        scope_to_org(db, org_id)
        document = db.get_one(Document, document_id)
        return document.status, document.failure_reason


# ---- Failing ----


def test_a_crash_on_the_last_attempt_fails_the_document_too(queue: Engine) -> None:
    document = add_document(queue, max_attempts=2)
    for _ in range(2):
        with pytest.raises(Crash):
            worker.run_once(queue, types(raises(Crash())))
        assert state(queue, document) == ("processing", None)
        expire_lock(queue, job_of(queue, document).id)

    assert worker.run_once(queue, types(raises(Crash()))) is False
    job = job_of(queue, document)
    assert (job.status, job.last_error) == ("failed", CRASH_MESSAGE)
    assert state(queue, document) == ("failed", "worker_crashed")
    assert [event.error_type for event in get_errors(queue)] == ["WorkerCrashed"]


@pytest.mark.parametrize(
    ("error", "reason", "last_error", "error_rows"),
    [
        (JobFailed(FailureReason.NO_TEXT_LAYER), "no_text_layer", "no_text_layer", 0),
        (ValueError("Sharma Traders"), "internal_error", "ValueError", 1),
    ],
)
def test_a_permanent_failure_fails_the_document_with_a_fixed_reason(
    queue: Engine, error: Exception, reason: str, last_error: str, error_rows: int
) -> None:
    document = add_document(queue)
    worker.run_once(queue, types(raises(error)))
    job = job_of(queue, document)
    assert (job.status, job.attempts, job.last_error) == ("failed", 1, last_error)
    assert state(queue, document) == ("failed", reason)
    assert len(get_errors(queue)) == error_rows  # a scan is not a fault in Mizan


def test_a_retry_leaves_the_document_alone_until_the_last_attempt(queue: Engine) -> None:
    document = add_document(queue, max_attempts=2)
    worker.run_once(queue, types(raises(TransientError())))
    assert state(queue, document) == ("processing", None)
    with queue.begin() as conn:
        conn.execute(text("UPDATE jobs SET run_after = now()"))
    worker.run_once(queue, types(raises(TransientError())))
    assert state(queue, document) == ("failed", "internal_error")


def test_job_and_document_fail_together_or_not_at_all(queue: Engine) -> None:
    def broken_hook(db: Session, job: ClaimedJob, reason: str) -> None:
        fail_document(db, job, reason)
        raise RuntimeError

    document = add_document(queue)
    assert worker.run_once(queue, types(raises(ValueError()), broken_hook)) is True
    assert job_of(queue, document).status == "running"  # its lease will bring it back
    assert state(queue, document) == ("processing", None)
    assert get_errors(queue) == []


def test_a_late_worker_cannot_fail_the_document(queue: Engine) -> None:
    def slow(db: Session, job: ClaimedJob) -> None:
        expire_lock(queue, job.id)
        assert jobs.claim(queue, {}) is not None  # another worker takes over
        raise ValueError

    document = add_document(queue)
    worker.run_once(queue, types(slow))
    assert state(queue, document) == ("processing", None)


def test_failing_a_document_that_cannot_be_seen_is_an_error_not_a_silent_no_op(
    queue: Engine,
) -> None:
    document = add_document(queue)
    job = jobs.claim(queue, {})
    assert job is not None
    with pytest.raises(LookupError), Session(queue) as db:  # no client set
        fail_document(db, job, "internal_error")
    assert state(queue, document) == ("processing", None)


def test_one_bad_row_does_not_stop_other_clients(
    queue: Engine,
    org_a: UUID,  # noqa: F811
    org_b: UUID,  # noqa: F811
    capsys: pytest.CaptureFixture[str],
) -> None:
    bad, crashed = add_document(queue, org_a, 1), add_document(queue, org_b, 1)
    for _ in range(2):
        jobs.claim(queue, {})
    for document in (bad, crashed):
        expire_lock(queue, job_of(queue, document).id)
    waiting = add_document(queue, org_b)
    failing = []

    def hook(db: Session, job: ClaimedJob, reason: str) -> None:
        failing.append(job.org_id)
        if job.org_id == org_a:
            raise RuntimeError("Sharma Traders")
        fail_document(db, job, reason)

    done = []
    handlers = types(lambda db, job: done.append(job.org_id), hook)
    assert worker.run_once(queue, handlers) is True
    assert done == [org_b]
    assert state(queue, crashed, org_b) == ("failed", "worker_crashed")
    assert state(queue, bad, org_a) == ("processing", None)
    assert job_of(queue, waiting).status == "done"

    # The bad row waits for another lease. Otherwise every claim, each second, would try it again.
    worker.run_once(queue, handlers)
    assert sorted(failing, key=str) == sorted([org_a, org_b], key=str)
    assert "Sharma" not in capsys.readouterr().out


# ---- Retrying ----


def fail(engine: Engine, document: UUID) -> None:
    worker.run_once(engine, types(raises(ValueError())))
    assert job_of(engine, document).status == "failed"


def retry(engine: Engine, document: UUID, org_id: UUID = TEST_ORG) -> bool:
    with Session(engine) as db, db.begin():
        return jobs.retry(db, org_id=org_id, key=f"ingest:{document}")


def test_enqueue_does_not_bring_a_failed_job_back_but_retry_does(queue: Engine) -> None:
    document = add_document(queue)
    fail(queue, document)
    with Session(queue) as db, db.begin():
        key = f"ingest:{document}"
        assert jobs.enqueue(db, "ingest", {}, org_id=TEST_ORG, key=key) is False
    assert job_of(queue, document).status == "failed"

    assert retry(queue, document) is True
    job = job_of(queue, document)
    assert (job.status, job.last_error) == ("queued", None)
    assert (job.attempts, job.max_attempts) == (1, 1 + jobs.MAX_ATTEMPTS)  # never reset
    claimed = jobs.claim(queue, {})
    assert claimed is not None
    assert claimed.attempts == 2


def test_the_normal_limit_is_the_tables_default(queue: Engine) -> None:
    assert job_of(queue, add_document(queue)).max_attempts == jobs.MAX_ATTEMPTS


@pytest.mark.parametrize("status", ["queued", "running", "done"])
def test_only_a_failed_job_can_be_retried(queue: Engine, status: str) -> None:
    document = add_document(queue)
    with queue.begin() as conn:
        conn.execute(text("UPDATE jobs SET status = :status"), {"status": status})
    assert retry(queue, document) is False
    assert job_of(queue, document).max_attempts == jobs.MAX_ATTEMPTS


def test_retry_does_not_touch_another_clients_job(
    queue: Engine,
    org_b: UUID,  # noqa: F811
) -> None:
    document = add_document(queue)
    fail(queue, document)
    assert retry(queue, document, org_b) is False
    assert job_of(queue, document).status == "failed"


def test_two_quick_clicks_give_one_retry(queue: Engine) -> None:
    document = add_document(queue)
    fail(queue, document)
    start = threading.Barrier(2)

    def click() -> bool:
        start.wait()
        return retry(queue, document)

    with ThreadPoolExecutor(2) as pool:
        clicks: list[Callable[[], bool]] = [pool.submit(click).result for _ in range(2)]
        assert sorted(result() for result in clicks) == [False, True]
    job = job_of(queue, document)
    assert (job.status, job.attempts, job.max_attempts) == ("queued", 1, 1 + jobs.MAX_ATTEMPTS)


def test_after_a_retry_the_waits_start_again_from_the_shortest(queue: Engine) -> None:
    """Otherwise a second failure keeps the document "being read" for minutes."""
    document = add_document(queue)

    def waits_until_failed() -> list[int]:
        waits: list[int] = []
        while True:
            worker.run_once(queue, types(raises(TransientError("ai_unavailable"))))
            job = job_of(queue, document)
            if job.status == "failed":
                return waits
            waits.append(int((job.run_after - job.updated_at).total_seconds()))
            with queue.begin() as conn:
                conn.execute(text("UPDATE jobs SET run_after = now()"))

    assert waits_until_failed() == [1, 2, 4, 8]
    for retries in (1, 2):
        assert retry(queue, document) is True
        assert waits_until_failed() == [1, 2, 4, 8]
        assert job_of(queue, document).attempts == (retries + 1) * jobs.MAX_ATTEMPTS  # never reset
