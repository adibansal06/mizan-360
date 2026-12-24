"""The worker: runs claimed jobs and records what happened. Runs as mizan_app."""

import json
import signal
from collections.abc import Callable
from datetime import timedelta
from uuid import UUID

import psycopg
import pytest
from sqlalchemy import Engine, create_engine, func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.orm import Session

from mizan import jobs, worker
from mizan.jobs import ClaimedJob, TransientError
from mizan.logging import configure_logging
from mizan.models import ErrorEvent, Job, Org
from mizan.worker import Handler, JobType
from tests.conftest import UNREACHABLE_URL
from tests.test_jobs import CRASH_MESSAGE, add_job, expire_lock, get_job

DOCUMENT_TEXT = "Invoice from Sharma Traders"


def types(handler: Handler) -> dict[str, JobType]:
    return {"extract": JobType(handler, lease=timedelta(minutes=5))}


def save_result(db: Session, job: ClaimedJob) -> None:
    """An idempotent handler. An org row stands in for a result; it is safe to write twice."""
    db.execute(insert(Org).values(name=f"result:{job.id}").on_conflict_do_nothing())


def raises(error: Exception) -> Handler:
    def handler(db: Session, job: ClaimedJob) -> None:
        save_result(db, job)
        raise error

    return handler


def results(engine: Engine) -> int:
    with Session(engine) as db:
        return db.scalar(select(func.count()).select_from(Org)) or 0


def make_due(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("UPDATE jobs SET run_after = now()"))


def test_nothing_to_do(queue: Engine) -> None:
    assert worker.run_once(queue, types(save_result)) is False


def test_success_saves_result_follow_up_and_done_together(queue: Engine) -> None:
    def handler(db: Session, job: ClaimedJob) -> None:
        save_result(db, job)
        jobs.enqueue(db, "reconcile", {}, key="next")

    job_id = add_job(queue, correlation_id="req-1")
    assert worker.run_once(queue, types(handler)) is True
    job = get_job(queue, job_id)
    assert (job.status, job.locked_until, job.last_error) == ("done", None, None)
    assert results(queue) == 1
    with Session(queue) as db:
        follow_up = db.scalars(select(Job).where(Job.idempotency_key == "next")).one()
    assert (follow_up.status, follow_up.correlation_id) == ("queued", "req-1")


def test_error_undoes_result_and_follow_up(queue: Engine) -> None:
    def handler(db: Session, job: ClaimedJob) -> None:
        save_result(db, job)
        jobs.enqueue(db, "reconcile", {}, key="next")
        raise ValueError

    add_job(queue)
    worker.run_once(queue, types(handler))
    assert results(queue) == 0
    with Session(queue) as db:
        assert db.scalars(select(Job.idempotency_key)).all() == ["k1"]


def test_claim_is_visible_to_others_while_the_handler_runs(queue: Engine) -> None:
    seen = []

    def handler(db: Session, job: ClaimedJob) -> None:
        other = get_job(queue, job.id)  # a second connection
        seen.append((other.status, other.attempts))

    add_job(queue)
    worker.run_once(queue, types(handler))
    assert seen == [("running", 1)]


def test_transient_error_is_retried_with_backoff_then_failed(queue: Engine) -> None:
    job_id = add_job(queue, max_attempts=3)
    handler = types(raises(TransientError("429")))

    for attempt, base in [(1, 1), (2, 2)]:
        worker.run_once(queue, handler)
        job = get_job(queue, job_id)
        assert (job.status, job.attempts, job.locked_until) == ("queued", attempt, None)
        assert job.last_error == "TransientError"
        assert base <= (job.run_after - job.updated_at).total_seconds() <= base + 1
        assert worker.run_once(queue, handler) is False  # not due yet
        make_due(queue)

    worker.run_once(queue, handler)
    job = get_job(queue, job_id)
    assert (job.status, job.attempts, job.last_error) == ("failed", 3, "TransientError")
    make_due(queue)
    assert worker.run_once(queue, handler) is False
    assert results(queue) == 0


def test_retry_that_succeeds_clears_the_error(queue: Engine) -> None:
    job_id = add_job(queue)
    worker.run_once(queue, types(raises(TransientError())))
    make_due(queue)
    worker.run_once(queue, types(save_result))
    job = get_job(queue, job_id)
    assert (job.status, job.attempts, job.last_error) == ("done", 2, None)


@pytest.mark.parametrize("error", [ValueError(DOCUMENT_TEXT), KeyError(DOCUMENT_TEXT)])
def test_permanent_error_fails_immediately(queue: Engine, error: Exception) -> None:
    job_id = add_job(queue, correlation_id="req-1")
    worker.run_once(queue, types(raises(error)))
    job = get_job(queue, job_id)
    assert (job.status, job.attempts, job.locked_until) == ("failed", 1, None)
    assert job.last_error == type(error).__name__
    with Session(queue) as db:
        event = db.scalars(select(ErrorEvent)).one()
    assert (event.source, event.category, event.error_type) == (
        "worker",
        "unhandled",
        type(error).__name__,
    )
    assert (event.route, event.request_id) == ("job:extract", "req-1")
    assert event.location is not None
    assert "test_worker.py" in event.location


def test_unknown_job_type_fails_immediately(queue: Engine) -> None:
    job_id = add_job(queue, job_type="mystery")
    worker.run_once(queue, types(save_result))
    job = get_job(queue, job_id)
    assert (job.status, job.last_error) == ("failed", "UnknownJobType")


@pytest.mark.parametrize(
    ("make_error", "retried"),
    [
        (TransientError, True),
        (lambda: OperationalError("x", None, psycopg.OperationalError()), True),  # can't connect
        (lambda: OperationalError("x", None, psycopg.errors.AdminShutdown()), True),
        (lambda: OperationalError("x", None, psycopg.errors.DeadlockDetected()), True),
        (lambda: OperationalError("x", None, psycopg.errors.SerializationFailure()), True),
        (lambda: OperationalError("x", None, psycopg.errors.QueryCanceled()), False),
        (lambda: ProgrammingError("x", None, psycopg.errors.UndefinedTable()), False),
        (TimeoutError, False),  # call_external() must turn this into TransientError
    ],
)
def test_which_errors_are_retried(make_error: Callable[[], Exception], retried: bool) -> None:
    assert jobs.is_transient(make_error()) is retried


def test_database_error_in_a_handler_is_recorded_as_one(queue: Engine) -> None:
    def handler(db: Session, job: ClaimedJob) -> None:
        db.execute(text("SELECT * FROM missing_table"))

    job_id = add_job(queue)
    worker.run_once(queue, types(handler))
    assert get_job(queue, job_id).last_error == "ProgrammingError"
    with Session(queue) as db:
        assert db.scalars(select(ErrorEvent.category)).one() == "database"


def test_job_that_always_crashes_the_worker_ends_as_failed(queue: Engine) -> None:
    class Crash(BaseException):
        """Stops the worker dead, like a killed process: nothing gets to clean up."""

    runs = 0

    def handler(db: Session, job: ClaimedJob) -> None:
        nonlocal runs
        runs += 1
        raise Crash

    job_id = add_job(queue, max_attempts=3)
    for _ in range(3):
        with pytest.raises(Crash):
            worker.run_once(queue, types(handler))
        expire_lock(queue, job_id)
    assert worker.run_once(queue, types(handler)) is False
    assert runs == 3
    job = get_job(queue, job_id)
    assert (job.status, job.last_error) == ("failed", CRASH_MESSAGE)


@pytest.mark.parametrize("error", [None, TransientError(), ValueError()])
def test_late_worker_cannot_change_a_reclaimed_job(queue: Engine, error: Exception | None) -> None:
    def slow(db: Session, job: ClaimedJob) -> None:
        expire_lock(queue, job.id)
        assert jobs.claim(queue, {}) is not None  # another worker takes over
        save_result(db, job)
        if error:
            raise error

    job_id = add_job(queue)
    worker.run_once(queue, types(slow))
    job = get_job(queue, job_id)
    assert (job.status, job.attempts, job.last_error) == ("running", 2, None)
    assert job.locked_until is not None
    assert results(queue) == 0
    with Session(queue) as db:
        assert db.scalars(select(ErrorEvent)).all() == []


def test_late_worker_cannot_revive_a_failed_job(queue: Engine) -> None:
    def slow(db: Session, job: ClaimedJob) -> None:
        expire_lock(queue, job.id)
        assert jobs.claim(queue, {}) is None  # marks this last attempt as crashed
        save_result(db, job)

    job_id = add_job(queue, max_attempts=1)
    worker.run_once(queue, types(slow))
    job = get_job(queue, job_id)
    assert (job.status, job.last_error) == ("failed", CRASH_MESSAGE)
    assert results(queue) == 0


def test_job_that_runs_twice_leaves_one_result(queue: Engine) -> None:
    def works_then_loses_its_lock(db: Session, job: ClaimedJob) -> None:
        save_result(db, job)
        db.commit()  # the work is saved, but the job is not marked done
        expire_lock(queue, job.id)
        raise SystemExit

    job_id = add_job(queue)
    with pytest.raises(SystemExit):
        worker.run_once(queue, types(works_then_loses_its_lock))
    worker.run_once(queue, types(save_result))
    job = get_job(queue, job_id)
    assert (job.status, job.attempts) == ("done", 2)
    assert results(queue) == 1


def test_logs_have_the_request_id_but_no_payload_or_error_text(
    queue: Engine, capsys: pytest.CaptureFixture[str]
) -> None:
    configure_logging("INFO")
    job_id = add_job(queue, correlation_id="req-1", payload={"note": "payload-marker"})
    worker.run_once(queue, types(raises(ValueError(DOCUMENT_TEXT))))
    output = capsys.readouterr().out
    assert "payload-marker" not in output
    assert "Sharma" not in output
    [line] = [e for e in map(json.loads, output.splitlines()) if e["event"] == "job_failed"]
    assert (line["request_id"], line["job_id"]) == ("req-1", str(job_id))
    assert (line["job_type"], line["error_type"]) == ("extract", "ValueError")


class Clock:
    """Stands in for time.sleep, and stops the worker after a number of sleeps."""

    def __init__(self, stop: worker.StopSignal, sleeps: int) -> None:
        self.stop, self.limit = stop, sleeps
        self.slept: list[float] = []

    def __call__(self, seconds: float) -> None:
        self.slept.append(seconds)
        if len(self.slept) >= self.limit:
            self.stop.request()


def test_loop_sleeps_only_when_there_is_nothing_to_do(queue: Engine) -> None:
    ids: list[UUID] = [add_job(queue, f"k{n}") for n in range(3)]
    stop = worker.StopSignal()
    clock = Clock(stop, sleeps=2)
    worker.run_forever(queue, types(save_result), stop, sleep=clock)
    assert clock.slept == [1, 1]
    assert {get_job(queue, job_id).status for job_id in ids} == {"done"}


def test_loop_survives_a_database_outage() -> None:
    engine = create_engine(UNREACHABLE_URL)
    stop = worker.StopSignal()
    clock = Clock(stop, sleeps=2)
    worker.run_forever(engine, {}, stop, sleep=clock)
    assert clock.slept == [1, 1]


def test_stop_finishes_the_current_job_and_takes_no_more(queue: Engine) -> None:
    stop = worker.StopSignal()

    def handler(db: Session, job: ClaimedJob) -> None:
        stop.request(signal.SIGTERM, None)
        save_result(db, job)

    first, second = add_job(queue, "k1"), add_job(queue, "k2")
    worker.run_forever(queue, types(handler), stop, sleep=lambda _: None)
    assert get_job(queue, first).status == "done"
    assert get_job(queue, second).status == "queued"
