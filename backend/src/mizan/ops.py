"""The health page: is each part working, what does the AI cost, and what went wrong lately.

Only this client's data. The tables of calls have row-level security; `jobs` has none, so every
query for it names the client.
"""

from collections.abc import Mapping
from datetime import datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import (
    ColumnElement,
    Integer,
    and_,
    case,
    cast,
    func,
    literal,
    null,
    or_,
    select,
    union_all,
)
from sqlalchemy.orm import Session

from mizan import google_connection
from mizan.auth import CurrentUser, Principal, require
from mizan.db import Db
from mizan.errors import error_responses
from mizan.llm_calls import TODAY, spent_today
from mizan.models import EmbeddingCall, ErrorEvent, IntegrationCall, Job, LlmCall
from mizan.policy import Permission

router = APIRouter(prefix="/api/v1/ops", tags=["ops"])

ENOUGH_CALLS = 20  # fewer say nothing about the slowest 5 per cent
LAST_ERRORS = 20
# No call takes this long, so its process died before it could save how it ended.
NEVER_ENDED = timedelta(minutes=10)
STUCK = timedelta(minutes=5)


class Kind(StrEnum):
    """What went wrong. Never a service's own words: they can quote us."""

    TIMEOUT = "timeout"
    CONNECTION = "connection"
    RATE_LIMITED = "rate_limited"
    SERVER_ERROR = "server_error"
    NOT_AUTHORISED = "not_authorised"
    BAD_REQUEST = "bad_request"
    BAD_ANSWER = "bad_answer"
    DAILY_LIMIT = "daily_limit"
    EXPIRED = "expired"
    NO_ACCESS = "no_access"
    API_DISABLED = "api_disabled"
    BAD_CLIENT = "bad_client"
    NO_ANSWER = "no_answer"  # it started, and nothing says how it ended
    JOB_FAILED = "job_failed"
    NOTHING_DONE = "nothing_done"  # work is waiting, and nobody does it
    UNHANDLED = "unhandled"
    DATABASE = "database"
    ERROR = "error"  # anything else


def _kind(status: str) -> Kind:
    return Kind(status) if status in set(Kind) else Kind.ERROR


class Where(StrEnum):
    EXTRACTION = "extraction"
    INVESTIGATION = "investigation"
    EMAIL_DRAFT = "email_draft"
    ASK = "ask"  # Ask Mizan
    QUESTION = "question"  # searching the policies
    DOCUMENT = "document"  # preparing a policy for the search
    GOOGLE_SHEET = "google_sheet"
    GOOGLE_EMAIL = "google_email"
    GOOGLE_CONNECTION = "google_connection"
    API = "api"
    BACKGROUND = "background"


_GOOGLE = {"sheets": Where.GOOGLE_SHEET, "gmail": Where.GOOGLE_EMAIL}


class CallsOut(BaseModel):
    purpose: str
    calls: int
    failed: int
    median_ms: int | None
    p95_ms: int | None = Field(description="Null if there were fewer than 20 calls.")
    input_tokens: int | None
    output_tokens: int | None = Field(description="Null: the provider reported none.")
    cached_tokens: int | None = Field(description="Of the input. Null: the provider didn't say.")
    cost_usd: Decimal = Field(
        description="At the provider's list price. A call without an answer counts at its highest."
    )


class BudgetOut(BaseModel):
    spent_usd: Decimal = Field(description="The same sum that stops AI calls at the limit.")
    limit_usd: Decimal
    used_percent: int = Field(description="At most 100.")


class ServiceName(StrEnum):
    AI = "ai"
    POLICY_SEARCH = "policy_search"
    GOOGLE = "google"
    JOBS = "jobs"


class ServiceState(StrEnum):
    WORKING = "working"
    FAILING = "failing"
    NO_CALLS = "no_calls"
    NOT_CONNECTED = "not_connected"


class ServiceOut(BaseModel):
    name: ServiceName
    state: ServiceState = Field(description="`working` only if the last call succeeded.")
    last_ok_at: datetime | None = None
    problem: Kind | None = Field(default=None, description="Of the last call.")
    since: datetime | None = Field(
        default=None, description="The first failure after the last call that succeeded."
    )
    ends_at: datetime | None = Field(
        default=None,
        description="Google, in its Testing mode: 7 days after it was last connected.",
    )


class JobsOut(BaseModel):
    waiting: int
    running: int
    failed_today: int
    oldest_due_s: int | None = Field(
        description="How long the oldest job that could start has waited, in seconds."
    )


class ErrorOut(BaseModel):
    at: datetime
    where: Where
    place: str | None = Field(description="The route or the type of job, never a real address.")
    what: Kind
    request_id: str | None


class UnexpectedOut(BaseModel):
    """Errors in Mizan itself. A service's own failure, or a scan without text, isn't one."""

    today: int
    week: int


class SummaryOut(BaseModel):
    checked_at: datetime
    services: list[ServiceOut]
    today: list[CallsOut] = Field(description="Since midnight in India.")
    week: list[CallsOut] = Field(description="Today and the six days before it.")
    budget: BudgetOut
    jobs: JobsOut
    unexpected: UnexpectedOut = Field(description="For the same two periods as the calls.")
    errors: list[ErrorOut] = Field(description="The last 20, the newest first.")


Admin = Annotated[Principal, Depends(require(Permission.SEE_HEALTH))]


@router.get("/summary", summary="See the system's health", responses=error_responses(401, 403))
def get_summary(request: Request, db: Db, user: CurrentUser, principal: Admin) -> SummaryOut:
    """Only for an Admin, and only about this client. Never a document's text, an address or a
    person's data."""
    now = db.execute(select(func.now())).scalar_one()
    settings = request.app.state.settings
    jobs, oldest_due = _jobs(db, principal.org_id, now)
    return SummaryOut(
        checked_at=now,
        services=[
            _service(db, ServiceName.AI, LlmCall),
            _service(db, ServiceName.POLICY_SEARCH, EmbeddingCall),
            _google(db, now, is_test_mode=settings.google_test_mode),
            _background(db, principal.org_id, now, oldest_due),
        ],
        today=_calls(db, TODAY),
        week=_calls(db, TODAY - timedelta(days=6)),
        budget=_budget(db, request.app.state.embedder.daily_budget),
        jobs=jobs,
        unexpected=_unexpected(db),
        errors=_errors(db),
    )


def _budget(db: Session, limit: Decimal) -> BudgetOut:
    spent = spent_today(db)
    used = min(100, int(spent * 100 / limit)) if limit else 100
    return BudgetOut(spent_usd=spent, limit_usd=limit, used_percent=used)


# ---- Calls ----


def _status(table: Any) -> ColumnElement[str]:
    """How a call ended. Null: it is still running."""
    if table is IntegrationCall:  # saved only when it has ended
        return IntegrationCall.status.expression
    died = table.created_at < func.now() - NEVER_ENDED
    return case(
        (table.status != "started", table.status), (died, literal("no_answer")), else_=null()
    )


def _calls(db: Session, since: Any) -> list[CallsOut]:
    def columns(table: Any, *tokens: Any) -> Any:
        return select(
            table.purpose, _status(table).label("status"), table.latency_ms, table.cost_usd,
            table.input_tokens, *tokens,
        ).where(table.created_at >= since)  # fmt: skip

    nothing = cast(null(), Integer)
    calls = union_all(
        columns(LlmCall, LlmCall.output_tokens.label("output"), LlmCall.cached_tokens.label("hit")),
        columns(EmbeddingCall, nothing.label("output"), nothing.label("hit")),
    ).subquery()
    c = calls.c
    rows = db.execute(
        select(
            c.purpose,
            func.count().label("calls"),
            func.count().filter(c.status != "ok").label("failed"),
            func.percentile_disc(0.5).within_group(c.latency_ms).label("median_ms"),
            func.percentile_disc(0.95).within_group(c.latency_ms).label("p95_ms"),
            func.sum(c.input_tokens).label("input_tokens"),
            func.sum(c.output).label("output_tokens"),
            func.sum(c.hit).label("cached_tokens"),
            func.sum(c.cost_usd).label("cost_usd"),
        )
        .group_by(c.purpose)
        .order_by(func.count().desc(), c.purpose)
    )
    found = [CallsOut.model_validate(dict(row._mapping)) for row in rows]
    for each in found:
        if each.calls < ENOUGH_CALLS:
            each.p95_ms = None
    return found


# ---- Services ----


def _service(db: Session, name: ServiceName, table: Any) -> ServiceOut:
    status = _status(table)
    return _from_last(db, name, status, table.created_at, status.is_not(None))


def _from_last(
    db: Session,
    name: ServiceName,
    status: ColumnElement[str],
    at: Any,
    ended: ColumnElement[bool],
) -> ServiceOut:
    """What the last call that has ended says."""
    last = db.execute(select(status, at).where(ended).order_by(at.desc()).limit(1)).one_or_none()
    if last is None:
        return ServiceOut(name=name, state=ServiceState.NO_CALLS)
    if last[0] == "ok":
        return ServiceOut(name=name, state=ServiceState.WORKING, last_ok_at=last[1])
    ok = db.scalar(select(at).where(ended, status == "ok").order_by(at.desc()).limit(1))
    failures = select(func.min(at)).where(ended, status != "ok")
    since = db.scalar(failures.where(at > ok) if ok else failures)
    return ServiceOut(
        name=name, state=ServiceState.FAILING, last_ok_at=ok, problem=_kind(last[0]), since=since
    )


def _google(db: Session, now: datetime, *, is_test_mode: bool) -> ServiceOut:
    found = _service(db, ServiceName.GOOGLE, IntegrationCall)
    credential = google_connection.current(db)
    if credential is None:
        return ServiceOut(
            name=found.name, state=ServiceState.NOT_CONNECTED, last_ok_at=found.last_ok_at
        )
    found.ends_at = google_connection.ends_at(credential, is_test_mode=is_test_mode)
    has_ended = found.ends_at is not None and found.ends_at <= now
    if credential.status != "connected" or has_ended:
        found.state, found.problem = ServiceState.FAILING, Kind.EXPIRED
        found.since = credential.updated_at if credential.status != "connected" else found.ends_at
    return found


# ---- Jobs ----


def _jobs(db: Session, org_id: UUID, now: datetime) -> tuple[JobsOut, datetime | None]:
    is_due = or_(
        and_(Job.status == "queued", Job.run_after <= now),
        and_(Job.status == "running", Job.locked_until < now),  # its worker died
    )
    row = db.execute(
        select(
            func.count().filter(Job.status == "queued"),
            func.count().filter(Job.status == "running"),
            func.count().filter(Job.status == "failed", Job.updated_at >= TODAY),
            func.min(Job.run_after).filter(is_due),
        ).where(Job.org_id == org_id, Job.status != "done")
    ).one()
    oldest: datetime | None = row[3]
    found = JobsOut(
        waiting=row[0], running=row[1], failed_today=row[2],
        oldest_due_s=int((now - oldest).total_seconds()) if oldest else None,
    )  # fmt: skip
    return found, oldest


def _background(
    db: Session, org_id: UUID, now: datetime, oldest_due: datetime | None
) -> ServiceOut:
    status = case((Job.status == "done", "ok"), else_="job_failed")
    ended = and_(Job.org_id == org_id, Job.status.in_(("done", "failed")))
    found = _from_last(db, ServiceName.JOBS, status, Job.updated_at, ended)
    if oldest_due and now - oldest_due >= STUCK:
        # A long queue that moves is all right. One that doesn't means that no worker runs.
        lately = select(func.count()).where(
            Job.org_id == org_id,
            or_(
                and_(Job.status.in_(("done", "failed")), Job.updated_at >= now - STUCK),
                and_(Job.status == "running", Job.locked_until >= now),
            ),
        )
        if not db.scalar(lately):
            found.state, found.problem = ServiceState.FAILING, Kind.NOTHING_DONE
            found.since = oldest_due
    return found


# ---- Errors ----


def _unexpected(db: Session) -> UnexpectedOut:
    at = ErrorEvent.occurred_at
    counts = select(func.count(), func.count().filter(at >= TODAY))
    week, today = db.execute(counts.where(at >= TODAY - timedelta(days=6))).one()
    return UnexpectedOut(today=today, week=week)


def _errors(db: Session) -> list[ErrorOut]:
    def failed(table: Any, where: Any) -> list[Any]:
        status = _status(table)
        query = select(
            table.created_at.label("at"), where.label("where"), status.label("what"),
            table.request_id,
        )  # fmt: skip
        newest = query.where(status != "ok").order_by(table.created_at.desc()).limit(LAST_ERRORS)
        return [dict(row._mapping) for row in db.execute(newest)]

    calls = failed(LlmCall, LlmCall.purpose) + failed(EmbeddingCall, EmbeddingCall.purpose)
    for call in failed(IntegrationCall, IntegrationCall.operation):
        service = call["where"].partition(".")[0]
        calls.append(call | {"where": _GOOGLE.get(service, Where.GOOGLE_CONNECTION)})
    events = db.scalars(
        select(ErrorEvent).order_by(ErrorEvent.occurred_at.desc()).limit(LAST_ERRORS)
    )
    found = [_error(call) for call in calls]
    found += [
        ErrorOut(
            at=event.occurred_at,
            where=Where.API if event.source == "api" else Where.BACKGROUND,
            place=event.route, what=_kind(event.category), request_id=event.request_id,
        )
        for event in events
    ]  # fmt: skip
    return sorted(found, key=lambda error: error.at, reverse=True)[:LAST_ERRORS]


def _error(call: Mapping[str, Any]) -> ErrorOut:
    return ErrorOut(
        at=call["at"], where=call["where"], place=None, what=_kind(call["what"]),
        request_id=call["request_id"],
    )  # fmt: skip
