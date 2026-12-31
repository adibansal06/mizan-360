"""Numbers over many invoices, and the filters that the list got for Ask Mizan. Everything is
compared with a plain count in Python, or with the length of the list."""

# ruff: noqa: F811 - the fixtures of other files

import time
from collections import defaultdict
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from statistics import median
from typing import Any
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from mizan import listing
from mizan.db import scope_to_org
from mizan.listing import DateOf, Filters, GroupBy, Numbers
from mizan.metrics import STOPPED, Step
from tests.invoices import EXAMPLES, NOON, PRICE, VALUE, Made, add_invoices, add_vendor
from tests.test_metrics import LIST, every, org, other, seen_by  # noqa: F401

pytestmark = pytest.mark.usefixtures("users")

Many = list[tuple[Made, Step, set[Any]]]


@pytest.fixture
def many(owner_engine: Engine, org: UUID, other: UUID) -> Many:
    """Every example three times, over four months, and the same for another client."""
    vendors = [add_vendor(owner_engine, org, name) for name in ("Beta", "alpha", None)]
    found = []
    for n, (made, step, problems) in enumerate(list(EXAMPLES.values()) * 3):
        at = datetime(2026, 9, 28, 12, tzinfo=UTC) + timedelta(days=n)
        mine = replace(
            made, at=at, printed=at.date() - timedelta(days=9) if n % 6 else None,
            total=f"{n + 1}.10", vendor=[*vendors, None][n % 4], order=f"PO-{n % 9}",
            currency="USD" if n % 5 == 0 else "INR",
            unsure=[["grand_total"], ["document_date"]][n % 2] if n % 7 == 0 else [],
            decided_at=at + timedelta(days=n % 8, hours=3),
        )  # fmt: skip
        found.append((mine, step, problems))
    add_invoices(owner_engine, org, [made for made, _, _ in found])
    add_invoices(owner_engine, other, [replace(made, vendor=None) for made, _, _ in found])
    return found


@pytest.fixture
def db(app: FastAPI, org: UUID) -> Any:
    with Session(app.state.engine) as session:
        scope_to_org(session, org)
        yield session


def by_hand(rows: Many) -> dict[str, Any]:
    sums: dict[str, Decimal] = defaultdict(Decimal)
    certain = [m for m, _, _ in rows if m.checked and "grand_total" not in m.unsure]
    for made in certain:
        sums[str(made.currency)] += Decimal(made.total or 0)
    days = [
        ((made.decided_at + timedelta(minutes=len(made.decisions) - 1)) - made.at).total_seconds()
        / 86400
        for made, step, _ in rows
        if step is Step.DECIDED
    ]
    return {
        "count": len(rows),
        "stopped": sum(step in STOPPED for _, step, _ in rows),
        "sums": dict(sums),
        "without_total": len(rows) - len(certain),
        "decided": len(days),
        "median_days": round(Decimal(str(median(days))), 1) if days else None,
    }


def shown(numbers: Numbers) -> dict[str, Any]:
    return {
        "count": numbers.count,
        "stopped": numbers.stopped,
        "sums": {each.currency: each.amount for each in numbers.totals},
        "without_total": numbers.without_total,
        "decided": numbers.decided,
        "median_days": numbers.median_days,
    }


# ---- The new filters ----


def test_an_exact_order_number(many: Many, seen_by: Callable[[str], TestClient]) -> None:
    client = seen_by("clerk")
    rows = every(client, order_number="PO-1")
    assert len(rows) == sum(m.checked and m.order == "PO-1" for m, _, _ in many) > 0
    assert {row["order_number"] for row in rows} == {"PO-1"}
    assert every(client, order_number="PO-") == []


def test_days_of_upload_are_days_in_india(
    owner_engine: Engine, org: UUID, seen_by: Callable[[str], TestClient]
) -> None:
    midnight = datetime(2026, 11, 30, 18, 30, tzinfo=UTC)  # 1 December begins in India
    second = timedelta(seconds=1)
    add_invoices(owner_engine, org, [
        Made(number="before", at=midnight - second), Made(number="first", at=midnight),
        Made(number="last", at=midnight + timedelta(days=1) - second),
        Made(number="after", at=midnight + timedelta(days=1)),
    ])  # fmt: skip
    client = seen_by("clerk")

    def numbers(**params: Any) -> list[str]:
        return [row["document_number"] for row in every(client, sort="oldest", **params)]

    assert numbers(uploaded_from="2026-12-01", uploaded_to="2026-12-01") == ["first", "last"]
    assert numbers(uploaded_from="2026-12-01") == ["first", "last", "after"]
    assert numbers(uploaded_to="2026-11-30") == ["before"]
    assert numbers(uploaded_from="2026-12-02", uploaded_to="2026-12-01") == []


def test_only_a_certain_printed_date_counts(
    owner_engine: Engine, org: UUID, seen_by: Callable[[str], TestClient]
) -> None:
    day = date(2026, 11, 5)
    add_invoices(owner_engine, org, [
        Made(number="yes", printed=day), Made(number="none"),
        Made(number="not certain", printed=day, unsure=["document_date"]),
        Made(number="other day", printed=day + timedelta(days=1)),
    ])  # fmt: skip
    [row] = every(seen_by("clerk"), dated_from="2026-11-05", dated_to="2026-11-05")
    assert row["document_number"] == "yes"


def test_the_counts_follow_the_new_filters(
    many: Many, seen_by: Callable[[str], TestClient]
) -> None:
    client = seen_by("manager")
    several: tuple[dict[str, Any], ...] = (
        {"order_number": "PO-1"}, {"uploaded_from": "2026-10-10", "uploaded_to": "2026-10-20"},
        {"dated_from": "2026-10-10"},
    )  # fmt: skip
    for kept in several:
        for each in client.get(f"{LIST}/counts", params=kept).json()["steps"]:
            assert each["count"] == len(every(client, step=each["step"], **kept))


def test_a_day_that_does_not_exist_is_refused(seen_by: Callable[[str], TestClient]) -> None:
    assert seen_by("clerk").get(LIST, params={"uploaded_from": "2026-02-30"}).status_code == 422


# ---- Numbers over many invoices ----


def test_numbers_equal_a_direct_count(db: Session, many: Many) -> None:
    assert shown(listing.numbers(db, Filters())) == by_hand(many)
    assert len(by_hand(many)["sums"]) == 2
    some = [row for row in many if row[0].order == "PO-1" and row[0].checked]
    assert shown(listing.numbers(db, Filters(order_number="PO-1"))) == by_hand(some)
    stopped = [row for row in many if row[1] in STOPPED]
    assert shown(listing.numbers(db, Filters(stopped=True))) == by_hand(stopped)


def test_nothing_is_not_known_and_never_zero(db: Session) -> None:
    nothing = listing.numbers(db, Filters())
    assert (nothing.count, nothing.totals, nothing.median_days) == (0, [], None)
    for by in GroupBy:
        assert listing.groups(db, Filters(), by) == []


def test_each_group_equals_a_direct_count(db: Session, many: Many) -> None:
    keys: dict[GroupBy, Callable[[tuple[Made, Step, set[Any]]], list[Any]]] = {
        GroupBy.VENDOR: lambda row: [str(row[0].vendor) if row[0].vendor else "none"],
        GroupBy.STEP: lambda row: [row[1].value],
        GroupBy.PROBLEM: lambda row: [kind.value for kind in row[2]],
        GroupBy.MONTH: lambda row: [f"{row[0].at:%Y-%m}"],
    }
    for by, keys_of in keys.items():
        expected: dict[str, Many] = defaultdict(list)
        for row in many:
            for key in keys_of(row):
                expected[key].append(row)
        found = {group.key: shown(group.numbers) for group in listing.groups(db, Filters(), by)}
        assert found == {key: by_hand(rows) for key, rows in expected.items()}, by


def test_months_can_go_by_the_printed_date(db: Session, many: Many) -> None:
    expected: dict[str | None, int] = defaultdict(int)
    for made, _, _ in many:
        is_certain = made.checked and made.printed and "document_date" not in made.unsure
        expected[f"{made.printed:%Y-%m}" if is_certain else None] += 1
    found = listing.groups(db, Filters(), GroupBy.MONTH, date_of=DateOf.PRINTED)
    assert {group.key: group.numbers.count for group in found} == expected
    assert expected[None] > 0


def test_a_group_has_its_vendors_name(db: Session, many: Many) -> None:
    names = {group.name for group in listing.groups(db, Filters(), GroupBy.VENDOR)}
    assert names == {"Beta", "alpha", None}


def test_an_average_has_two_decimals(owner_engine: Engine, org: UUID, db: Session) -> None:
    add_invoices(owner_engine, org, [Made(total=t) for t in ("10.00", "10.00", "10.05")])
    [total] = listing.numbers(db, Filters()).totals
    assert (total.amount, total.count, total.average) == (Decimal("30.05"), 3, Decimal("10.02"))


def test_two_thousand_invoices_take_under_300_ms(
    owner_engine: Engine, org: UUID, db: Session
) -> None:
    vendors = [add_vendor(owner_engine, org, f"Vendor {n}") for n in range(20)]
    kinds: list[Made] = [Made([PRICE]), Made([VALUE]), Made(), Made([PRICE], decisions=["reject"])]
    add_invoices(owner_engine, org, [
        replace(kinds[n % 4], vendor=vendors[n % 20], number=f"I-{n}",
                at=NOON - timedelta(hours=n))
        for n in range(2000)
    ])  # fmt: skip
    with owner_engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.exec_driver_sql("ANALYZE")
    listing.groups(db, Filters(), GroupBy.VENDOR)  # the first one also plans and compiles
    for by in GroupBy:
        started = time.perf_counter()
        listing.groups(db, Filters(), by)
        assert time.perf_counter() - started < 0.3, by
