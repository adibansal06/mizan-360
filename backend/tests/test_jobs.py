"""The job queue. Runs as mizan_app, so these tests also prove the database grants."""

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from typing import Any
from uuid import UUID

import pytest
import structlog
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session

from mizan import jobs
from mizan.db import scope_to_org
from mizan.models import ErrorEvent, Job
from tests.conftest import TEST_ORG

LEASES = {"extract": timedelta(minutes=5), "ingest": timedelta(minutes=2)}
DOCUMENT = {"document_id": "d1"}
CRASH_MESSAGE = "worker crashed or timed out on final attempt"


def add_job(
    engine: Engine,
    key: str = "k1",
    job_type: str = "extract",
    org_id: UUID = TEST_ORG,
    **columns: Any,
) -> UUID:
    """Enqueue a job, then set any columns the test needs."""
    with Session(engine) as db, db.begin():
        assert jobs.enqueue(db, job_type, {"document_id": "d1"}, org_id=org_id, key=key)
        mine = (Job.org_id == org_id, Job.idempotency_key == key)
        job = db.scalars(select(Job).where(*mine)).one()
        for name, value in columns.items():
            setattr(job, name, value)
        return job.id


def get_job(engine: Engine, job_id: UUID) -> Job:
    with Session(engine) as db:
        return db.get_one(Job, job_id)


def get_errors(engine: Engine) -> list[ErrorEvent]:
    """The error rows that the test client can see."""
    with Session(engine) as db:
        scope_to_org(db, TEST_ORG)
        return list(db.scalars(select(ErrorEvent)))


def expire_lock(engine: Engine, job_id: UUID) -> None:
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE jobs SET locked_until = now() - interval '1 second' WHERE id = :id"),
            {"id": job_id},
        )


@pytest.fixture
def request_id() -> Iterator[str]:
    with structlog.contextvars.bound_contextvars(request_id="req-1"):
        yield "req-1"


def test_queue_runs_as_the_limited_role(queue: Engine) -> None:
    with queue.connect() as conn:
        assert conn.scalar(text("SELECT current_user")) == "mizan_app"


def test_same_key_enqueued_twice_makes_one_job(queue: Engine) -> None:
    with Session(queue) as db, db.begin():
        assert jobs.enqueue(db, "extract", DOCUMENT, org_id=TEST_ORG, key="d1") is True
        assert jobs.enqueue(db, "extract", DOCUMENT, org_id=TEST_ORG, key="d1") is False
    with Session(queue) as db:
        job = db.scalars(select(Job)).one()
    assert (job.status, job.attempts, job.max_attempts) == ("queued", 0, 5)
    assert job.payload == {"document_id": "d1"}


def test_enqueue_is_undone_with_the_callers_transaction(queue: Engine) -> None:
    with Session(queue) as db:
        jobs.enqueue(db, "extract", {}, org_id=TEST_ORG, key="k1")
        db.rollback()
        assert db.scalars(select(Job)).all() == []


def test_enqueue_keeps_the_request_id(queue: Engine, request_id: str) -> None:
    assert get_job(queue, add_job(queue)).correlation_id == request_id


def test_claim_returns_nothing_when_the_queue_is_empty(queue: Engine) -> None:
    assert jobs.claim(queue, LEASES) is None


def test_claim_is_already_committed_when_it_returns(queue: Engine) -> None:
    job_id = add_job(queue)
    claimed = jobs.claim(queue, LEASES)
    assert claimed is not None
    assert (claimed.id, claimed.type, claimed.attempts) == (job_id, "extract", 1)
    assert claimed.payload == {"document_id": "d1"}
    saved = get_job(queue, job_id)  # a separate connection
    assert (saved.status, saved.attempts) == ("running", 1)


def test_job_scheduled_for_later_is_not_claimed(queue: Engine) -> None:
    job_id = add_job(queue)
    with queue.begin() as conn:
        conn.execute(text("UPDATE jobs SET run_after = now() + interval '1 minute'"))
    assert jobs.claim(queue, LEASES) is None
    assert get_job(queue, job_id).status == "queued"


def test_claim_order_is_run_after_then_created_at_then_id(queue: Engine) -> None:
    # (key, run_after, created_at) in minutes ago; the two "tie" jobs differ only by id.
    ages = [("tie1", 1, 1), ("tie2", 1, 1), ("older", 1, 9), ("due_first", 5, 0)]
    ids = {key: add_job(queue, key) for key, _, _ in ages}
    with queue.begin() as conn:
        for key, run_after, created_at in ages:
            conn.execute(
                text(
                    "UPDATE jobs SET run_after = date_trunc('hour', now()) - :r * interval '1 min',"
                    " created_at = date_trunc('hour', now()) - :c * interval '1 min' WHERE id = :id"
                ),
                {"r": run_after, "c": created_at, "id": ids[key]},
            )
    claimed = [job.id for job in iter(lambda: jobs.claim(queue, LEASES), None)]
    ties = sorted([ids["tie1"], ids["tie2"]])
    assert claimed == [ids["due_first"], ids["older"], *ties]


@pytest.mark.parametrize(
    ("job_type", "minutes"),
    [("extract", 5), ("ingest", 2), ("unknown", jobs.DEFAULT_LEASE.total_seconds() / 60)],
)
def test_lease_depends_on_the_job_type(queue: Engine, job_type: str, minutes: float) -> None:
    job_id = add_job(queue, job_type=job_type)
    jobs.claim(queue, LEASES)
    job = get_job(queue, job_id)
    assert job.locked_until is not None
    assert job.locked_until - job.updated_at == timedelta(minutes=minutes)


def test_expired_lock_is_reclaimed_but_a_live_one_is_not(queue: Engine) -> None:
    job_id = add_job(queue)
    jobs.claim(queue, LEASES)
    assert jobs.claim(queue, LEASES) is None

    expire_lock(queue, job_id)
    again = jobs.claim(queue, LEASES)
    assert again is not None
    assert (again.id, again.attempts) == (job_id, 2)


def test_expired_lock_at_max_attempts_is_failed_not_reclaimed(queue: Engine) -> None:
    job_id = add_job(queue, max_attempts=2, correlation_id="req-1")
    for _ in range(2):
        assert jobs.claim(queue, LEASES) is not None
        expire_lock(queue, job_id)

    assert jobs.claim(queue, LEASES) is None
    job = get_job(queue, job_id)
    assert (job.status, job.attempts, job.locked_until) == ("failed", 2, None)
    assert job.last_error == CRASH_MESSAGE
    [event] = get_errors(queue)
    assert (event.source, event.category, event.error_type) == (
        "worker",
        "unhandled",
        "WorkerCrashed",
    )
    assert (event.route, event.request_id) == ("job:extract", "req-1")


def test_last_attempt_still_running_is_left_alone(queue: Engine) -> None:
    job_id = add_job(queue, max_attempts=1)
    jobs.claim(queue, LEASES)
    assert jobs.claim(queue, LEASES) is None
    assert get_job(queue, job_id).status == "running"


def test_failing_an_exhausted_job_does_not_block_the_next_job(queue: Engine) -> None:
    dead = add_job(queue, "dead", max_attempts=1)
    jobs.claim(queue, LEASES)
    expire_lock(queue, dead)
    healthy = add_job(queue, "healthy")
    claimed = jobs.claim(queue, LEASES)
    assert claimed is not None
    assert claimed.id == healthy
    assert get_job(queue, dead).status == "failed"


def test_two_workers_never_claim_the_same_job(queue: Engine) -> None:
    expected = {add_job(queue, f"k{n}") for n in range(40)}
    start = Barrier(2)

    def drain() -> list[UUID]:
        start.wait()
        return [job.id for job in iter(lambda: jobs.claim(queue, LEASES), None)]

    with ThreadPoolExecutor(2) as pool:
        workers = [pool.submit(drain) for _ in range(2)]
        claimed = [job_id for worker in workers for job_id in worker.result(timeout=30)]
    assert len(claimed) == 40
    assert set(claimed) == expected


def test_claim_skips_a_job_another_worker_has_locked(queue: Engine) -> None:
    first, second = add_job(queue, "k1"), add_job(queue, "k2")
    with queue.begin() as other:
        other.execute(text("SELECT 1 FROM jobs WHERE id = :id FOR UPDATE"), {"id": first})
        claimed = jobs.claim(queue, LEASES)
    assert claimed is not None
    assert claimed.id == second


@pytest.mark.parametrize(
    ("attempts", "base"), [(1, 1), (2, 2), (3, 4), (4, 8), (9, 256), (10, 300), (50, 300)]
)
def test_backoff_doubles_up_to_a_cap_plus_jitter(attempts: int, base: int) -> None:
    delays = [jobs.backoff(attempts).total_seconds() for _ in range(50)]
    assert all(base <= delay <= base + 1 for delay in delays)
    assert len(set(delays)) > 1
