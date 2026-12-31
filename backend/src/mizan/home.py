"""Home: what waits for whom, in one request (PRODUCT_REQUIREMENTS §3 row 10)."""

from collections import Counter
from collections.abc import Callable
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Any

import structlog
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session

from mizan import listing, metrics
from mizan.auth import Principal, require
from mizan.db import Db
from mizan.documents import ListedDocument, StepCount, listed, step_counts
from mizan.errors import error_responses, record_error
from mizan.listing import SHEET_STATUSES, Filters, Found, Sheet, Sort
from mizan.metrics import ACTS_OF_ROLE, STOPPED, Acts, Step, StoppedBy
from mizan.models import TrackerConnection, User
from mizan.policy import Permission, Role

log = structlog.get_logger(__name__)
router = APIRouter(prefix="/api/v1/home", tags=["home"])

OLDEST = 5
MOST_PROBLEMS = 7


class ProblemCount(BaseModel):
    problems: list[StoppedBy] = Field(
        description="One kind. The last entry can have several: all that are left."
    )
    count: int = Field(description="Stopped invoices with any of them. Each counts once.")


class TotalOut(BaseModel):
    currency: str
    amount: Decimal


class StoppedOut(BaseModel):
    count: int
    totals: list[TotalOut] = Field(
        description="What these invoices ask for, as printed on them. Not money saved."
    )
    without_total: int = Field(description="How many of them have no certain total or currency.")


class SheetOut(BaseModel):
    needs_choice: int = Field(description="A person has changed or deleted something in the sheet.")
    not_written: int


class Part(StrEnum):
    INVOICES = "invoices"
    OLDEST = "oldest"
    STOPPED = "stopped"
    SHEET = "sheet"


class HomeOut(BaseModel):
    total: int | None = Field(description="All invoices. The steps add up to it.")
    steps: list[StepCount] | None = Field(description="All ten, also with 0.")
    problems: list[ProblemCount] | None = Field(
        description="What stops invoices, the most frequent first. One invoice can have several."
    )
    oldest: list[ListedDocument] | None = Field(
        description="Up to five invoices that wait for your role, the oldest upload first."
    )
    stopped: StoppedOut | None = Field(
        description="Every invoice that is not being read, not unreadable, not ready to clear and"
        " not decided."
    )
    sheet: SheetOut | None = Field(description="Null if no Google Sheet is connected.")
    failed: list[Part] = Field(description="Parts that couldn't be loaded. They are null.")


def oldest_of(db: Session, acts: Acts) -> list[Found]:
    return listing.page(db, Filters(acts=acts), sort=Sort.OLDEST, limit=OLDEST)[0]


def _invoices(db: Session) -> tuple[Counter[Step], list[ProblemCount]]:
    by_step: Counter[Step] = Counter()
    sets: Counter[frozenset[str]] = Counter()
    for step, problems, count in metrics.count_by_step_and_problems(db):
        by_step[step] += count
        sets[problems] += count

    def having(kinds: set[StoppedBy]) -> int:
        return sum(count for problems, count in sets.items() if problems & kinds)

    order = [*StoppedBy]
    found = [kind for kind in order if having({kind})]
    named = sorted(
        (kind for kind in found if kind is not StoppedBy.OTHER),
        key=lambda kind: (-having({kind}), order.index(kind)),
    )[:MOST_PROBLEMS]
    rest = [kind for kind in found if kind not in named]
    groups = [[kind] for kind in named] + ([rest] if rest else [])
    return by_step, [
        ProblemCount(problems=kinds, count=having(set(kinds))) for kinds in groups
    ]  # fmt: skip


def _stopped(db: Session) -> StoppedOut:
    steps = metrics.next_steps()
    known = steps.c.total_is_certain
    rows = db.execute(
        select(
            steps.c.currency, func.sum(steps.c.total).filter(known),
            func.count().filter(known), func.count(),
        )
        .where(metrics.among(steps, STOPPED))
        .group_by(steps.c.currency)
        .order_by(func.count().desc(), steps.c.currency)
    ).all()  # fmt: skip
    return StoppedOut(
        count=sum(count for *_, count in rows),
        totals=[
            TotalOut(currency=currency, amount=amount)
            for currency, amount, _, _ in rows
            if amount is not None
        ],
        without_total=sum(count - certain for *_, certain, count in rows),
    )


def _sheet(db: Session) -> SheetOut | None:
    in_use = select(exists().where(TrackerConnection.replaced_at.is_(None)))
    if not db.scalar(in_use):
        return None

    def count(kind: Sheet) -> int:
        chosen = listing.last_decisions(SHEET_STATUSES[kind]).subquery()
        return db.scalar(select(func.count()).select_from(chosen)) or 0

    return SheetOut(
        needs_choice=count(Sheet.NEEDS_CHOICE), not_written=count(Sheet.NOT_WRITTEN)
    )  # fmt: skip


@router.get("", summary="Get what waits for whom", responses=error_responses(401, 403))
def get_home(
    request: Request,
    db: Db,
    principal: Annotated[Principal, Depends(require(Permission.READ_RECORDS))],
) -> HomeOut:
    """Every invoice has one next step, and each count is the length of the list that
    `GET /documents` gives with the same `step`, `acts`, `problem` or `sheet`.

    Everything counts for a role, not for one person: an invoice that waits for a Finance Manager
    can still refuse you, for example because you corrected a value on it. `GET
    /documents/{id}/result` says so. A client app has no role, so its `oldest` is empty.
    """
    failed: list[Part] = []

    def load[T](part: Part, read: Callable[[], T]) -> T | None:
        """If one part fails, the rest is still shown."""
        try:
            with db.begin_nested():
                return read()
        except Exception as exc:
            log.exception("home_part_failed", part=part.value)
            record_error(
                request.app.state.engine, exc, source="api", route=request.url.path,
                request_id=request.state.request_id, org_id=principal.org_id,
            )  # fmt: skip
            failed.append(part)
            return None

    caller = principal.caller
    acts = ACTS_OF_ROLE.get(Role(caller.role)) if isinstance(caller, User) else None
    invoices: Any = load(Part.INVOICES, lambda: _invoices(db))
    by_step, problems = invoices or (None, None)
    oldest = load(Part.OLDEST, lambda: oldest_of(db, acts) if acts else [])
    return HomeOut(
        total=None if by_step is None else sum(by_step.values()),
        steps=None if by_step is None else step_counts(by_step),
        problems=problems,
        oldest=None if oldest is None else [listed(found) for found in oldest],
        stopped=load(Part.STOPPED, lambda: _stopped(db)),
        sheet=load(Part.SHEET, lambda: _sheet(db)),
        failed=failed,
    )
