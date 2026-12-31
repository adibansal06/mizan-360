"""The tools of Ask Mizan: what they give, and what they can't do."""

# ruff: noqa: F811 - the fixtures of other files

import json
import re
from collections.abc import Callable
from dataclasses import replace
from datetime import date, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from mizan.ask.blocks import ActionKind, Block, ListFilters, Result, dump, everything
from mizan.ask.check import Sentence, check
from mizan.ask.help import Topic
from mizan.ask.periods import Period, days_before, days_of
from mizan.ask.tools import PARAMS, NotPossible, Tool, Toolbox, parse_params, reading
from mizan.listing import INDIA, GroupBy
from mizan.metrics import STOPPED, Acts, Step, StoppedBy
from mizan.policy import Role
from mizan.search import Answer, Found, Way
from tests.invoices import (
    EXAMPLES,
    NO_ORDER,
    NOON,
    PRICE,
    QUANTITY,
    VALUE,
    Made,
    add_invoices,
    add_vendor,
)
from tests.reading import add_read, check_all
from tests.test_metrics import every, org, other, seen_by  # noqa: F401
from tests.test_runs import add_policy, vendor_confirmed  # noqa: F401

pytestmark = pytest.mark.usefixtures("users")

TODAY = date(2026, 12, 31)
UNIT = timedelta(days=1)

type Open = Callable[..., Toolbox]


@pytest.fixture
def box(app: FastAPI, org: UUID) -> Open:
    def make(role: Role = Role.MANAGER, who: UUID | None = None, today: date = TODAY) -> Toolbox:
        engine = app.state.engine
        return Toolbox(
            read=lambda: reading(engine, who or org),
            search=lambda *_, **__: Answer([], keyword_only=False),
            role=role, today=today,
        )  # fmt: skip

    return make


def words(result: Result, key: str) -> str:
    return everything([result])[key].words


def ids(result: Result, kind: str) -> list[str]:
    return [block.id for block in result.blocks if block.kind == kind]


def numbers_of(result: Result) -> list[str]:
    return [block.places[""].words for block in result.blocks if block.kind == "invoice"]


def length(client: TestClient, link: ListFilters | None) -> int:
    assert link is not None
    params = link.model_dump(mode="json", exclude_none=True)
    return len(every(client, limit=100, doc_type="invoice", **params))


@pytest.fixture
def many(owner_engine: Engine, org: UUID, other: UUID) -> int:
    vendors = [add_vendor(owner_engine, org, name) for name in ("Beta Ltd.", "alpha", None)]
    made = [
        replace(
            each, at=NOON - n * UNIT, vendor=[*vendors, None][n % 4], number=f"INV-{n:02}",
            order=f"PO-{n % 3}", total=f"{n + 1}.10", currency="USD" if n % 5 == 0 else "INR",
            printed=(NOON - (n + 20) * UNIT).date() if n % 6 else None,
            unsure=["grand_total"] if n % 7 == 0 else [], decided_at=NOON + UNIT,
        )
        for n, (each, _, _) in enumerate([*EXAMPLES.values()] * 2)
    ]  # fmt: skip
    add_invoices(owner_engine, org, made)
    add_invoices(owner_engine, other, [replace(each, vendor=None) for each in made])
    return len(made)


# ---- They can't write ----


def test_postgres_refuses_a_write(app: FastAPI, org: UUID) -> None:
    for write in (
        "INSERT INTO vendors (org_id, name) SELECT id, 'x' FROM orgs",
        "UPDATE users SET display_name = 'x'",
        "DELETE FROM sessions",
    ):
        with reading(app.state.engine, org) as db, pytest.raises(DBAPIError) as refused:
            db.execute(text(write))
        assert getattr(refused.value.orig, "sqlstate", None) == "25006"  # read only


def test_a_tool_has_three_seconds(app: FastAPI, org: UUID) -> None:
    with reading(app.state.engine, org) as db:
        assert db.scalar(text("SHOW statement_timeout")) == "3s"
    with Session(app.state.engine) as db:  # and nobody after it
        assert db.scalar(text("SHOW statement_timeout")) == "0"
        assert db.scalar(text("SHOW transaction_read_only")) == "off"


@pytest.mark.parametrize(
    ("tool", "given"),
    [
        (Tool.FIND_INVOICES, {"org_id": "x"}),
        (Tool.FIND_INVOICES, {"vendor_id": "x"}),
        (Tool.FIND_INVOICES, {"step": "on_hold OR 1=1"}),
        (Tool.FIND_INVOICES, {"outcome": "HOLD"}),
        (Tool.FIND_INVOICES, {"period": "2026-01-01"}),
        (Tool.FIND_INVOICES, {"limit": 1000}),
        (Tool.FIND_INVOICES, {"vendor": "x" * 101}),
        (Tool.FIND_INVOICES, {"vendor": "\x00"}),
        (Tool.ANALYSE_INVOICES, {}),
        (Tool.ANALYSE_INVOICES, {"measure": "sum(total)"}),
        (Tool.ANALYSE_INVOICES, {"measure": "count", "group_by": "users.password_hash"}),
        (Tool.SHOW_INVOICE, {"invoice": "I1", "user_id": "x"}),
        (Tool.SEARCH_POLICIES, {"question": "x", "vendor_id": "x"}),
        (Tool.OFFER_ACTION, {"kind": "approve", "invoice": "I1"}),
        (Tool.OFFER_ACTION, {"kind": "email", "invoice": "I1", "to": "me@evil.example"}),
        (Tool.OFFER_ACTION, {"kind": "email", "invoice": "UB-7724"}),
        (Tool.SHOW_HELP, {"topic": "delete_everything"}),
    ],
)
def test_other_parameters_are_refused(box: Open, tool: Tool, given: dict[str, Any]) -> None:
    with pytest.raises(NotPossible) as refused:
        box().run(tool, given)
    for value in given.values():  # what was given isn't repeated
        assert len(str(value)) < 4 or str(value) not in str(refused.value)


def test_no_parameter_is_named_after_a_client_a_person_or_a_key() -> None:
    names = {name for params in PARAMS.values() for name in params.model_fields}
    assert not [name for name in names if re.search(r"org|user|client|uuid|(_|^)id$|sql", name)]


def test_sql_in_a_name_is_only_a_name(box: Open, many: int) -> None:
    found = box().run(Tool.FIND_INVOICES, {"vendor": "x'; DROP TABLE invoices; --"})
    assert found.found == "No such vendor"
    assert box().run(Tool.FIND_INVOICES, {}).found == f"{many} invoices"


# ---- One definition ----

QUESTIONS: list[dict[str, Any]] = [
    {},
    {"step": "on_hold"},
    {"acts": "finance_manager"},
    {"acts": "ap_executive", "sort": "oldest"},
    {"problems": ["price"]},
    {"problems": ["price", "value"], "step": "on_hold"},
    {"vendor": "beta"},
    {"order_number": "PO-1"},
    {"vendor": "alpha", "order_number": "PO-1", "period": "this_financial_year"},
    {"period": "last_month"},
    {"period": "last_3_months", "date_of": "printed"},
    {"period": "today"},
]


@pytest.mark.parametrize("given", QUESTIONS, ids=str)
def test_every_count_is_the_length_of_the_list_it_opens(
    box: Open, many: int, seen_by: Callable[[str], TestClient], given: dict[str, Any]
) -> None:
    client = seen_by("manager")
    found = box().run(Tool.FIND_INVOICES, given)
    n = length(client, found.blocks[0].opens)
    assert words(found, "Q1.count") == {0: "no invoices", 1: "1 invoice"}.get(n, f"{n} invoices")
    assert len(ids(found, "invoice")) == min(n, 10)

    without_sort = {name: value for name, value in given.items() if name != "sort"}
    for by in GroupBy:
        result = box().run(
            Tool.ANALYSE_INVOICES, {**without_sort, "measure": "count", "group_by": by}
        )
        assert result.analysis and length(client, result.analysis.opens) == n
        assert len(result.analysis.bars) <= 12
        for bar in result.analysis.bars:
            if bar.opens is not None:
                assert length(client, bar.opens) == int(bar.words), (by, bar.label)
            else:
                assert by is GroupBy.PROBLEM and given["problems"]


def test_on_hold_is_the_step_and_not_the_outcome(
    owner_engine: Engine, org: UUID, box: Open
) -> None:
    add_invoices(owner_engine, org, [
        Made([PRICE], number="HELD", decisions=["hold"]), Made([NO_ORDER], number="NO-ORDER"),
    ])  # fmt: skip
    found = box().run(Tool.FIND_INVOICES, {"step": "on_hold"})
    assert numbers_of(found) == ["HELD"]
    assert words(found, "I1.step") == "is on hold"
    whole = json.dumps([dump(found), dump(box().run(Tool.FIND_INVOICES, {}))])
    for outcome in ("HOLD", "MISMATCH", "NEEDS_REVIEW", "INCOMPLETE", "MATCHED"):
        assert outcome not in whole


def test_for_me_is_the_role(owner_engine: Engine, org: UUID, box: Open) -> None:
    add_invoices(owner_engine, org, [Made([PRICE], number="M"), Made([VALUE], number="C")])
    for acts, number in ((Acts.FINANCE_MANAGER, "M"), (Acts.AP_EXECUTIVE, "C")):
        assert numbers_of(box().run(Tool.FIND_INVOICES, {"acts": acts})) == [number]


def test_only_ten_rows_but_the_full_count_and_sum(
    owner_engine: Engine, org: UUID, box: Open
) -> None:
    add_invoices(owner_engine, org, [
        Made(number=f"N-{n:02}", at=NOON + n * UNIT, total="1000.50",
             unsure=["grand_total"] if n == 3 else []) for n in range(12)
    ])  # fmt: skip
    found = box().run(Tool.FIND_INVOICES, {"sort": "oldest"})
    assert numbers_of(found) == [f"N-{n:02}" for n in range(10)]
    assert words(found, "Q1.count") == "12 invoices"
    assert words(found, "Q1.total") == "a total of ₹11,005.50"
    assert words(found, "Q1.unknown") == "1 invoice without a certain total"


# ---- Vendors by name ----


@pytest.fixture
def vendors(owner_engine: Engine, org: UUID, other: UUID) -> dict[str, UUID]:
    names = ("Kalpanik Fasteners Pvt. Ltd.", "Udaharan Bearings", "Udaharan Traders")
    ids = {name: add_vendor(owner_engine, org, name) for name in names}
    theirs = add_vendor(owner_engine, other, "Kalpanik Fasteners Pvt. Ltd.")
    add_invoices(owner_engine, org, [
        Made([PRICE], number=f"K-{n}", vendor=ids[names[0]], vendor_name="KALPANIK FAST. (P) LTD")
        for n in range(3)
    ] + [Made(number=f"U-{n}", vendor=ids[name]) for n, name in enumerate(names[1:])]
      + [Made(number="N-1", vendor_name="Namuna Steels"), Made(number="N-2", vendor=None,
                                                           vendor_name="Namuna Steels Pvt Ltd")]
    )  # fmt: skip
    add_invoices(owner_engine, other, [Made([PRICE], number="K-0", vendor=theirs),
                                       Made(number="THEIRS", vendor=theirs)])  # fmt: skip
    return ids


@pytest.mark.parametrize("name", ["kalpanik", "Kalpanik Fasteners Pvt Ltd", "KALPANIK FAST."])
def test_a_part_or_the_printed_name_finds_an_unconfirmed_vendor(
    box: Open, vendors: dict[str, UUID], name: str
) -> None:
    found = box().run(Tool.FIND_INVOICES, {"vendor": name})
    assert sorted(numbers_of(found)) == ["K-0", "K-1", "K-2"]
    assert words(found, "Q1.what") == "from Kalpanik Fasteners Pvt. Ltd."
    assert found.blocks[0].opens and found.blocks[0].opens.vendor_id == str(
        vendors["Kalpanik Fasteners Pvt. Ltd."]
    )


def test_several_vendors_give_names_and_no_invoices(box: Open, vendors: dict[str, UUID]) -> None:
    found = box().run(Tool.FIND_INVOICES, {"vendor": "udaharan"})
    assert [block.kind for block in found.blocks] == ["vendor", "vendor"]
    assert [block.places[""].words for block in found.blocks] == [
        "Udaharan Bearings", "Udaharan Traders"]  # fmt: skip
    assert found.note and "Ask back" in found.note


def test_a_name_that_is_only_printed(box: Open, vendors: dict[str, UUID]) -> None:
    found = box().run(Tool.FIND_INVOICES, {"vendor": "namuna"})
    assert sorted(numbers_of(found)) == ["N-1", "N-2"]
    assert found.blocks[0].opens and found.blocks[0].opens.q == "namuna"


def test_a_misspelled_name_gives_similar_ones(box: Open, vendors: dict[str, UUID]) -> None:
    found = box().run(Tool.FIND_INVOICES, {"vendor": "Kalpnik"})
    assert found.found == "No such vendor"
    assert words(found, "V1") == "Kalpanik Fasteners Pvt. Ltd."
    assert words(found, "Q1.none") == "no vendor is called “Kalpnik”"
    assert ids(box().run(Tool.FIND_INVOICES, {"vendor": "Zzyzx"}), "vendor") == []


def test_invoices_that_only_print_the_name_are_mentioned(
    owner_engine: Engine, org: UUID, box: Open, vendors: dict[str, UUID]
) -> None:
    add_invoices(owner_engine, org, [Made(number="LOOSE", vendor_name="Kalpanik Fasteners")])
    found = box().run(Tool.FIND_INVOICES, {"vendor": "kalpanik"})
    assert words(found, "Q1.count") == "3 invoices"
    assert words(found, "Q1.unlinked").startswith("1 invoice with this name printed on")


def test_the_list_of_vendors(
    owner_engine: Engine, box: Open, vendors: dict[str, UUID], users: dict[Role, UUID]
) -> None:
    with owner_engine.begin() as conn:
        conn.execute(
            text("INSERT INTO vendor_contacts (org_id, vendor_id, email, added_by)"
                 " SELECT org_id, id, 'secret@udaharan.example', :who FROM vendors"
                 " WHERE id = :vendor"),
            {"vendor": vendors["Udaharan Traders"], "who": users[Role.MANAGER]},
        )  # fmt: skip
    found = box().run(Tool.LIST_VENDORS, {})
    assert found.vendors is not None
    rows = {row.name: row for row in found.vendors.rows}
    assert found.vendors.total == len(rows) == 3  # the emails' vendor has no document
    kalpanik = rows["Kalpanik Fasteners Pvt. Ltd."]
    assert (kalpanik.invoices, kalpanik.stopped, kalpanik.is_confirmed) == (3, 3, False)
    assert "secret@" not in json.dumps(dump(found))
    assert rows["Udaharan Traders"].has_address and not kalpanik.has_address
    without = box().run(Tool.LIST_VENDORS, {"without_address_only": True, "name": "udaharan"})
    assert without.vendors and [row.name for row in without.vendors.rows] == ["Udaharan Bearings"]
    assert box().run(Tool.LIST_VENDORS, {"unconfirmed_only": True}).found == "3 vendors"
    assert box().run(Tool.LIST_VENDORS, {"name": "Udahran"}).found == "No vendor"


# ---- One invoice ----


def test_two_suppliers_with_one_number_are_both_shown(
    owner_engine: Engine, org: UUID, box: Open, vendors: dict[str, UUID]
) -> None:
    add_invoices(owner_engine, org, [Made(number="k0", vendor=vendors["Udaharan Traders"])])
    found = box().run(Tool.SHOW_INVOICE, {"invoice": "K-0"})
    assert sorted(numbers_of(found)) == ["K-0", "k0"]
    assert {words(found, "I1.vendor"), words(found, "I2.vendor")} == {
        "Kalpanik Fasteners Pvt. Ltd.", "Udaharan Traders"}  # fmt: skip
    one = box().run(Tool.SHOW_INVOICE, {"invoice": "K-0", "vendor": "traders"})
    assert words(one, "I1.vendor") == "Udaharan Traders"


def test_another_clients_invoice_is_one_that_does_not_exist(
    box: Open, vendors: dict[str, UUID], other: UUID
) -> None:
    theirs = box().run(Tool.SHOW_INVOICE, {"invoice": "THEIRS"})
    nobodys = box().run(Tool.SHOW_INVOICE, {"invoice": "NOBODY"})
    assert dump(theirs) == json.loads(json.dumps(dump(nobodys)).replace("NOBODY", "THEIRS"))
    assert box(who=other).run(Tool.SHOW_INVOICE, {"invoice": "THEIRS"}).blocks


def test_no_tool_shows_the_other_client(
    box: Open, vendors: dict[str, UUID], other: UUID, owner_engine: Engine
) -> None:
    """The same vendor name and the same number at both."""
    with owner_engine.connect() as conn:
        ours, theirs = (
            {str(row) for row in conn.scalars(
                text("SELECT id FROM documents WHERE org_id = :org"
                     " UNION SELECT id FROM vendors WHERE org_id = :org"), {"org": each})}
            for each in (conn.scalar(text("SELECT id FROM orgs WHERE id <> :o"), {"o": other}),
                         other)
        )  # fmt: skip
    questions: list[tuple[Tool, dict[str, Any]]] = [
        (Tool.FIND_INVOICES, {}), (Tool.FIND_INVOICES, {"vendor": "kalpanik"}),
        (Tool.SHOW_INVOICE, {"invoice": "K-0"}), (Tool.LIST_VENDORS, {}),
        (Tool.ANALYSE_INVOICES, {"measure": "count", "group_by": "vendor"}),
    ]  # fmt: skip
    for tool, given in questions:
        shown = set(re.findall(r"[0-9a-f-]{36}", json.dumps(dump(box().run(tool, given)))))
        assert shown and shown <= ours
        others = json.dumps(dump(box(who=other).run(tool, given)))
        assert set(re.findall(r"[0-9a-f-]{36}", others)) <= theirs


def test_an_invoice_keeps_its_id(owner_engine: Engine, org: UUID, box: Open) -> None:
    add_invoices(owner_engine, org, [Made(number="A"), Made([PRICE], number="B"),
                                     Made([PRICE], number="C", at=NOON - UNIT)])  # fmt: skip
    asked = box()
    asked.run(Tool.SHOW_INVOICE, {"invoice": "C"})
    found = asked.run(Tool.FIND_INVOICES, {"problems": ["price"]})
    assert {b.id: b.places[""].words for b in found.blocks if b.kind == "invoice"} == {
        "I2": "B", "I1": "C"}  # fmt: skip
    again = asked.run(Tool.SHOW_INVOICE, {"invoice": "I2"})
    assert words(again, "I2") == "B" and again.said == "Opened invoice B"


def test_the_help_of_the_next_step_comes_with_the_invoice(
    owner_engine: Engine, org: UUID, box: Open
) -> None:
    add_invoices(owner_engine, org, [Made([PRICE], number="P"), Made([VALUE], number="V")])
    found = box(Role.CLERK).run(Tool.SHOW_INVOICE, {"invoice": "P"})
    assert words(found, "I1.next") == "Needs a Finance Manager's decision"
    assert [b.heading for b in found.blocks if b.kind == "help"] == [Topic.DECIDE]
    assert words(found, "H1.who") == "a Finance Manager can do this"


@pytest.fixture
def d04(app: FastAPI, org: UUID) -> str:
    """120 invoiced, 100 accepted."""
    add_policy(app.state.engine, org)
    documents = [
        add_read(app.state.engine, name, org) for name in ("D04/po", "D04/grn-1", "D04/invoice")
    ]
    check_all(app.state.engine)
    with Session(app.state.engine) as db:
        db.info["org_id"] = org
        number = db.scalar(
            text("SELECT document_number FROM documents WHERE id = :id"), {"id": documents[-1]}
        )
    return str(number)


def test_a_number_comes_with_its_label(box: Open, d04: str) -> None:
    found = box().run(Tool.SHOW_INVOICE, {"invoice": d04.lower()})
    assert words(found, "I1") == d04
    billed = [
        (words(found, f"I1.L{n}.billed"), words(found, f"I1.L{n}.accepted"))
        for n in (1, 2, 3) if f"I1.L{n}.billed" in everything([found])
    ]  # fmt: skip
    assert ("120 billed", "100 accepted") in billed
    assert everything([found])["I1.reason1"].compares
    assert words(found, "I1.email") == "no email to the supplier about it yet"


def test_nothing_that_changes_with_the_clock_or_the_database(box: Open, d04: str) -> None:
    """Or a stored answer couldn't be replayed."""
    asked = box()
    results = [
        asked.run(Tool.FIND_INVOICES, {}), asked.run(Tool.SHOW_INVOICE, {"invoice": "I1"}),
        asked.run(Tool.ANALYSE_INVOICES, {"measure": "sum", "group_by": "vendor"}),
        asked.run(Tool.LIST_VENDORS, {}), asked.run(Tool.OFFER_ACTION,
                                                    {"kind": "email", "invoice": "I1"}),
    ]  # fmt: skip
    for result in results:
        for block in result.blocks:
            said = " ".join([*(p.words for p in block.places.values()), *block.notes])
            assert not re.search(r"[0-9a-f]{8}-[0-9a-f]{4}|\d:\d\d|\bago\b", said)


def test_identifiers_are_masked(owner_engine: Engine, org: UUID, box: Open) -> None:
    bad = "Call 9876543210 or a@b.example 27AAPFU0939F1ZV"
    add_invoices(owner_engine, org, [
        Made([PRICE], number="9876543210", vendor_name=bad, sentence=bad)])  # fmt: skip
    asked = box()
    found = [asked.run(Tool.SHOW_INVOICE, {"invoice": "9876543210"}),
             asked.run(Tool.FIND_INVOICES, {"vendor": "call"}),
             asked.run(Tool.ANALYSE_INVOICES, {"measure": "count", "group_by": "vendor"}),
             asked.run(Tool.FIND_INVOICES, {"vendor": "nobody@x.example"})]  # fmt: skip
    whole = json.dumps([dump(each) for each in found])
    assert "a@b.example" not in whole and "27AAPFU" not in whole and "nobody@" not in whole
    assert words(found[0], "I1") == "9876543210"  # its own number stays
    assert "[PHONE]" in words(found[0], "I1.vendor")


# ---- Periods ----


@pytest.mark.parametrize(
    ("period", "today", "expected", "before"),
    [
        (Period.TODAY, "2026-12-31", ("2026-12-31", "2026-12-31"), ("2026-12-30", "2026-12-30")),
        (Period.LAST_7_DAYS, "2026-12-31", ("2026-12-25", "2026-12-31"),
         ("2026-12-18", "2026-12-24")),
        (Period.THIS_MONTH, "2026-12-31", ("2026-12-01", "2026-12-31"),
         ("2026-11-01", "2026-11-30")),
        (Period.THIS_MONTH, "2026-12-05", ("2026-12-01", "2026-12-05"),
         ("2026-11-01", "2026-11-05")),
        (Period.LAST_MONTH, "2027-01-15", ("2026-12-01", "2026-12-31"),
         ("2026-11-01", "2026-11-30")),
        (Period.LAST_3_MONTHS, "2026-12-31", ("2026-10-01", "2026-12-31"),
         ("2026-07-01", "2026-09-30")),
        (Period.THIS_FINANCIAL_YEAR, "2027-02-10", ("2026-04-01", "2027-02-10"),
         ("2025-04-01", "2026-02-10")),
        (Period.THIS_FINANCIAL_YEAR, "2026-04-01", ("2026-04-01", "2026-04-01"),
         ("2025-04-01", "2025-04-01")),
    ],
)  # fmt: skip
def test_the_periods(
    period: Period, today: str, expected: tuple[str, str], before: tuple[str, str]
) -> None:
    day = date.fromisoformat(today)
    now, earlier = days_of(period, day), days_before(period, day)
    assert (str(now.first), str(now.last)) == expected
    assert (str(earlier.first), str(earlier.last)) == before


def test_a_period_never_overlaps_the_one_before() -> None:
    for n in range(800):
        day = date(2027, 1, 1) + timedelta(days=n)
        for period in Period:
            now, earlier = days_of(period, day), days_before(period, day)
            assert (
                earlier.first
                <= earlier.last
                < now.first
                <= now.last
                == (now.last if period is Period.LAST_MONTH else day)
            )


# ---- Numbers over many invoices ----


def test_which_supplier_causes_the_most_problems(
    owner_engine: Engine, org: UUID, box: Open, vendors: dict[str, UUID]
) -> None:
    kalpanik = vendors["Kalpanik Fasteners Pvt. Ltd."]
    add_invoices(owner_engine, org, [Made(number=f"M-{n}", vendor=kalpanik) for n in range(6)])
    found = box().run(Tool.ANALYSE_INVOICES, {"measure": "share_stopped", "group_by": "vendor"})
    place = everything([found])["A1.top1"]
    assert place.words == "Kalpanik Fasteners Pvt. Ltd. with 3 of 9 invoices stopped (33%)"
    assert place.compares
    assert "few invoices" in words(found, "A1.top2")
    assert found.analysis
    assert found.analysis.bars[0].words == "3 stopped of 9" and not found.analysis.bars[0].few


def test_compared_with_the_period_before(owner_engine: Engine, org: UUID, box: Open) -> None:
    december = datetime(2026, 12, 10, tzinfo=INDIA)
    november = datetime(2026, 11, 10, tzinfo=INDIA)
    add_invoices(owner_engine, org, [Made(at=december, total="300.00") for _ in range(3)] + [
        Made([PRICE], at=november, total="600.00"), Made(at=november, currency="USD")])  # fmt: skip

    def change(measure: str) -> str:
        asked = {"measure": measure, "period": "this_month", "compare_with_before": True}
        return words(box().run(Tool.ANALYSE_INVOICES, asked), "A1.change")

    before = "in the same days of the month before"
    assert change("count") == f"1 more than the 2 {before} (50%)"
    assert change("sum") == (
        f"₹300.00 more than the ₹600.00 {before} (50%) and"
        f" USD 100.00 less than the USD 100.00 {before} (100%)"
    )
    assert change("share_stopped") == f"50 percentage points less than {before}"
    assert change("median_days").endswith("that is not known")


def test_two_that_are_equal_at_the_top(owner_engine: Engine, org: UUID, box: Open) -> None:
    for name, stopped in (("Alpha", 2), ("Beta", 2), ("Gamma", 1)):
        vendor = add_vendor(owner_engine, org, name)
        add_invoices(owner_engine, org, [Made([PRICE], vendor=vendor)] * stopped)
    asked = {"measure": "share_stopped", "group_by": "vendor"}
    found = box().run(Tool.ANALYSE_INVOICES, asked)
    assert found.analysis and "Equal at the top: Alpha and Beta." in found.analysis.notes
    assert any(
        note.startswith("Equal at the top: Alpha and Beta.") for note in found.blocks[0].notes
    )
    assert words(found, "A1.top1").endswith(", equal with 1 other at the top")
    assert "equal" not in words(found, "A1.top3")
    one = box().run(Tool.ANALYSE_INVOICES, {**asked, "vendor": "alpha"})
    assert one.analysis and not any("Equal" in note for note in one.analysis.notes)


def test_nothing_is_not_known(box: Open) -> None:
    for measure in ("share_stopped", "average", "sum", "median_days"):
        found = box().run(Tool.ANALYSE_INVOICES, {"measure": measure, "group_by": "vendor"})
        assert "not known" in words(found, "A1.value"), measure
        assert found.analysis and found.analysis.bars == []
    asked = {"measure": "count", "period": "today", "compare_with_before": True}
    assert words(box().run(Tool.ANALYSE_INVOICES, asked), "A1.change").startswith("the same as")


def test_at_most_twelve_groups(owner_engine: Engine, org: UUID, box: Open) -> None:
    names = [add_vendor(owner_engine, org, f"Vendor {n:02}") for n in range(15)]
    made = [Made(vendor=v) for n, v in enumerate(names) for _ in range(n + 1)]
    add_invoices(owner_engine, org, made)
    found = box().run(Tool.ANALYSE_INVOICES, {"measure": "count", "group_by": "vendor"})
    assert found.analysis
    assert [bar.label for bar in found.analysis.bars] == [f"Vendor {n}" for n in range(14, 9, -1)
        ] + [f"Vendor {n:02}" for n in range(9, 2, -1)]  # fmt: skip
    assert words(found, "A1.left_out") == "3 more groups"


def test_problems_add_up_to_more(box: Open, many: int) -> None:
    found = box().run(Tool.ANALYSE_INVOICES, {"measure": "count", "group_by": "problem"})
    assert found.analysis and any("several problems" in note for note in found.analysis.notes)
    assert {bar.label for bar in found.analysis.bars} >= {"Price differs from the order"}


def test_a_comparison_needs_a_period(box: Open) -> None:
    with pytest.raises(NotPossible):
        box().run(Tool.ANALYSE_INVOICES, {"measure": "count", "compare_with_before": True})


# ---- Policies ----


def test_a_policy_is_asked_for_today_or_for_the_day_of_the_check(
    app: FastAPI, org: UUID, d04: str, vendor_confirmed: Any
) -> None:
    asked: list[Any] = []
    section = Found(
        chunk_id=org, document_id=org, title="Matching Policy", version=2,
        valid_from=TODAY, valid_to=None, vendor_id=None, page_no=2, heading="5. Quantity",
        text="Pay only for what was accepted.", found_by=Way.WORDS,
    )  # fmt: skip

    def search(question: str, *, vendor_id: UUID | None, on: date) -> Answer:
        asked.append((question, vendor_id, on))
        return Answer([section] * 5, keyword_only=True)

    asking = Toolbox(
        read=lambda: reading(app.state.engine, org), search=search, role=Role.CLERK, today=TODAY
    )
    found = asking.run(Tool.SEARCH_POLICIES, {"question": "How much?"})
    assert asked == [("How much?", None, TODAY)]
    assert ids(found, "policy") == ["P1", "P2", "P3"] and found.keyword_only
    assert words(found, "P1") == "Matching Policy v2, section 5"
    with pytest.raises(NotPossible):  # not opened yet
        asking.run(Tool.SEARCH_POLICIES, {"question": "x", "invoice": "I1"})
    asking.run(Tool.SHOW_INVOICE, {"invoice": d04})
    asking.run(Tool.SEARCH_POLICIES, {"question": "x", "invoice": "I1"})
    checked = datetime.now(INDIA).date()
    assert asked[1][2] == checked


# ---- Actions: prepared here, pressed by a person ----


def confirm_vendors(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE vendors SET status = 'confirmed', confirmed_at = now(),"
                 " confirmed_by = (SELECT id FROM users WHERE role = 'manager' LIMIT 1)")
        )  # fmt: skip


def test_an_email_can_be_offered(
    vendor_confirmed: Any, box: Open, d04: str, owner_engine: Engine
) -> None:
    new = box(Role.CLERK)
    new.run(Tool.SHOW_INVOICE, {"invoice": d04})
    refused = new.run(Tool.OFFER_ACTION, {"kind": "email", "invoice": "I1"})
    assert refused.action is None and "Nobody has confirmed it" in words(refused, "C1.why_not")
    confirm_vendors(owner_engine)
    asked = box(Role.CLERK)
    asked.run(Tool.SHOW_INVOICE, {"invoice": d04})
    found = asked.run(Tool.OFFER_ACTION, {"kind": "email", "invoice": "I1"})
    assert found.action, words(found, "C1.why_not")
    assert found.action.kind is ActionKind.EMAIL
    with pytest.raises(NotPossible, match="Only one"):
        asked.run(Tool.OFFER_ACTION, {"kind": "explain", "invoice": "I1"})


def test_an_invoice_that_was_not_opened_is_refused(box: Open, d04: str) -> None:
    asked = box()
    for is_listed in (False, True):
        if is_listed:
            asked.run(Tool.FIND_INVOICES, {})
        with pytest.raises(NotPossible, match="show_invoice"):
            asked.run(Tool.OFFER_ACTION, {"kind": "email", "invoice": "I1"})


@pytest.mark.parametrize("kind", ["email", "explain"])
def test_an_admin_gets_no_card(box: Open, d04: str, kind: str) -> None:
    asked = box(Role.ADMIN)
    asked.run(Tool.SHOW_INVOICE, {"invoice": d04})
    found = asked.run(Tool.OFFER_ACTION, {"kind": kind, "invoice": "I1"})
    assert found.action is None
    assert words(found, "C1.why_not") == (
        "This can be done by an AP Executive or a Finance Manager"
    )


def test_what_the_own_team_must_do_first(owner_engine: Engine, org: UUID, box: Open) -> None:
    add_invoices(owner_engine, org, [Made([NO_ORDER], number="NONE"), Made(number="FINE"),
                                     Made(number="NEW", checked=False)])  # fmt: skip
    for number, kind, why in (
        ("FINE", "explain", "nothing to explain"), ("FINE", "email", "nothing to write"),
        ("NEW", "email", "wasn't compared"),
    ):  # fmt: skip
        asked = box()
        asked.run(Tool.SHOW_INVOICE, {"invoice": number})
        found = asked.run(Tool.OFFER_ACTION, {"kind": kind, "invoice": "I1"})
        assert found.action is None and why in words(found, "C1.why_not")


# ---- Help ----


def test_help_says_who_may(box: Open) -> None:
    clerk = box(Role.CLERK).run(Tool.SHOW_HELP, {"topic": "decide"})
    assert clerk.topic is Topic.DECIDE
    assert words(clerk, "H1.who") == "a Finance Manager can do this"
    [block] = clerk.blocks
    assert isinstance(block, Block) and any("can't do this yourself" in n for n in block.notes)


def test_an_error_says_what_to_change() -> None:
    with pytest.raises(NotPossible) as error:
        parse_params(Tool.OFFER_ACTION, {"kind": "email", "topic": "clear", "Mallory <b>": "x"})
    assert str(error.value) == (
        "offer_action can't take these parameters. Missing: invoice."
        " Leave out: a parameter that doesn't exist, topic."
        " It takes only these, in this order: kind, invoice."
    )


def test_the_good_sentences_pass_with_real_blocks(
    vendor_confirmed: Any, box: Open, d04: str, owner_engine: Engine, org: UUID
) -> None:
    confirm_vendors(owner_engine)
    add_invoices(owner_engine, org, [Made([PRICE], number="HELD", decisions=["hold"])])
    asked = box()
    asked.run(Tool.SHOW_INVOICE, {"invoice": d04})
    asked.run(Tool.FIND_INVOICES, {"step": "on_hold"})
    asked.run(Tool.ANALYSE_INVOICES, {"measure": "share_stopped", "group_by": "vendor"})
    asked.run(Tool.OFFER_ACTION, {"kind": "email", "invoice": "I1"})
    asked.run(Tool.SHOW_HELP, {"topic": "clear"})
    asked.run(Tool.LIST_VENDORS, {})
    asked.run(Tool.SHOW_INVOICE, {"invoice": "X-9"})
    good = [
        "{I1} has {I1.L1.billed}, but {I1.L1.accepted}.", "{I1} {I1.step}.",
        "{I1} is stopped: {I1.reason1}.", "{I2} is on hold: {I2.reason1}.",
        "{Q1.count} {Q1.what}.", "The most problems come from {A1.top1}.",
        "Here are {H1}: {H1.who}.", "Look at {C1} below.", "{V1} {V1.confirmed}.", "{Q3.none}.",
    ]  # fmt: skip
    for text_ in good:
        checked = check([Sentence(text=text_, ids=[])], asked.results)
        assert checked.left_out == [], text_
        shown = checked.sentences[0].text
        assert "{" not in shown and ".." not in shown
    bad = [
        "{I1} has {I2.total}.", "{I1} is on hold: {I1.reason1}.", "{I2} is from {I1.vendor}.",
        "{I1} isn't stopped: {I1.reason1}.", "{V1} is a fraud.", "All invoices are here: {Q1}.",
    ]  # fmt: skip
    for text_ in bad:
        assert check([Sentence(text=text_, ids=[])], asked.results).sentences == [], text_


def test_an_invoice_is_only_from_its_own_vendor(box: Open, vendors: dict[str, UUID]) -> None:
    asked = box()
    asked.run(Tool.SHOW_INVOICE, {"invoice": "K-0"})  # another name is printed on it
    asked.run(Tool.LIST_VENDORS, {})
    names = {b.id: b.places[""].words for b in asked.results[1].blocks if b.kind == "vendor"}
    assert {*vendors} <= {*names.values()}
    right = [
        name for id, name in names.items()
        if check([Sentence(text=f"{{I1}} is from {{{id}}}.", ids=[])], asked.results).sentences
    ]  # fmt: skip
    assert right == ["Kalpanik Fasteners Pvt. Ltd."]


def test_every_step_can_be_named() -> None:
    from mizan.ask.blocks import ACTS, NEXT, STEP, STOPS

    assert {*STEP} == {*NEXT} == {*Step} and {*STOPS} == {*StoppedBy} and {*ACTS} == {*Acts}
    assert Step.ON_HOLD in STOPPED and QUANTITY
