"""Who acts next: one rule for Home, the list and the invoice page."""

from collections import Counter, defaultdict
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, event, select, text
from sqlalchemy.orm import Session

from mizan import listing, metrics
from mizan.db import scope_to_org
from mizan.home import oldest_of
from mizan.listing import Filters, Sort
from mizan.metrics import ACTS_FOR, STEPS_OF, STOPPED, Acts, Step, StoppedBy
from mizan.policy import Role
from tests.conftest import as_app, log_in
from tests.invoices import (
    EXAMPLES,
    NOON,
    PRICE,
    VALUE,
    Made,
    add_invoices,
    add_tracker,
    add_vendor,
)
from tests.test_isolation import add_org, add_user

pytestmark = pytest.mark.usefixtures("users")

LIST, HOME = "/api/v1/documents", "/api/v1/home"


@pytest.fixture
def org(owner_engine: Engine) -> UUID:
    with owner_engine.connect() as conn:
        found: UUID = conn.scalars(text("SELECT id FROM orgs")).one()
    return found


@pytest.fixture
def other(owner_engine: Engine, users: Any) -> UUID:
    """Another client, with somebody who can look at it."""
    org = add_org(owner_engine, "Another client")
    add_user(owner_engine, org, "stranger", Role.MANAGER)
    return org


@pytest.fixture
def seen_by(app: FastAPI) -> Callable[[str], TestClient]:
    def who(username: str) -> TestClient:
        client = TestClient(app)
        log_in(client, username)
        return client

    return who


def every(client: TestClient, limit: int = 4, **params: Any) -> list[Any]:
    """All rows of the list, page by page to the end."""
    rows: list[Any] = []
    cursor: dict[str, str] = {}
    while True:
        answer = client.get(LIST, params={"limit": limit, **params, **cursor})
        assert answer.status_code == 200, answer.text
        rows += answer.json()["items"]
        if answer.json()["next_cursor"] is None:
            assert answer.json()["total"] == len(rows)
            return rows
        cursor = {"cursor": answer.json()["next_cursor"]}


# ---- The rule ----


@pytest.mark.parametrize("name", EXAMPLES)
def test_each_invoice_has_one_next_step(
    app: FastAPI, owner_engine: Engine, org: UUID, name: str
) -> None:
    made, step, problems = EXAMPLES[name]
    [document] = add_invoices(owner_engine, org, [made])
    with Session(app.state.engine) as db:
        scope_to_org(db, org)
        found = metrics.of(db, UUID(document))
        [row], _ = listing.page(db, Filters())
        steps = metrics.next_steps()
        shown = db.scalars(select(steps.c.problems)).one()
    assert found and (found.step, found.acts) == (step, ACTS_FOR[step])
    assert (row.step, set(shown)) == (step, problems)
    assert (row.problem in problems) if problems else row.problem is None


def test_the_made_up_invoices_open(
    owner_engine: Engine, org: UUID, seen_by: Callable[[str], TestClient]
) -> None:
    manager = seen_by("manager")
    for document in add_invoices(owner_engine, org, [made for made, _, _ in EXAMPLES.values()]):
        for part in ("result", "history"):
            answer = manager.get(f"/api/v1/documents/{document}/{part}")
            assert answer.status_code == 200, answer.text


def test_every_step_belongs_to_one_who_acts() -> None:
    listed = [step for steps in STEPS_OF.values() for step in steps]
    assert sorted(listed) == sorted(Step) and {step for _, step, _ in EXAMPLES.values()} == {*Step}


def test_the_type_a_person_has_chosen_is_not_in_question(
    app: FastAPI, owner_engine: Engine, org: UUID, seen_by: Callable[[str], TestClient]
) -> None:
    add_invoices(owner_engine, org, [Made(detected_type="purchase_order")])
    clerk = seen_by("clerk")
    assert [row["step"] for row in every(clerk)] == ["check_values"]
    with owner_engine.begin() as conn:
        conn.execute(
            text("UPDATE documents SET type_chosen_at = now(),"
                 " type_chosen_by = (SELECT id FROM users WHERE username = 'clerk')")
        )  # fmt: skip
    assert [row["step"] for row in every(clerk)] == ["clear"]


# ---- Home, the database and the list agree ----


@pytest.fixture
def many(owner_engine: Engine, org: UUID, other: UUID) -> dict[str, tuple[Made, Step, set[Any]]]:
    """Every example, for two clients, with several vendors and two currencies."""
    vendors = [add_vendor(owner_engine, org, name) for name in ("Beta", "alpha", None)]
    examples = {}
    for n, (name, (made, step, problems)) in enumerate(EXAMPLES.items()):
        sheet = ("conflict", "failed", "written")[n % 3] if made.decisions else None
        mine = replace(
            made, at=NOON + timedelta(hours=n), total=f"{n + 1}.10", sheet=sheet,
            vendor=[*vendors, None][n % 4], number=f"INV-{n:02}",
            currency="USD" if n % 5 == 0 else "INR", unsure=["grand_total"] if n % 7 == 0 else [],
        )  # fmt: skip
        examples[name] = (mine, step, problems)
    # The same for the other client, so that a leak would double a number.
    theirs = [replace(made, vendor=None, sheet=None) for made, _, _ in examples.values()]
    add_invoices(owner_engine, org, [made for made, _, _ in examples.values()])
    add_invoices(owner_engine, other, theirs)
    return examples


@pytest.mark.parametrize("role", ["clerk", "manager", "admin"])
def test_every_number_on_home_is_the_length_of_its_list(
    many: dict[str, tuple[Made, Step, set[Any]]], seen_by: Callable[[str], TestClient], role: str
) -> None:
    client = seen_by(role)
    home = client.get(HOME).json()
    assert home["failed"] == []
    direct = Counter(step for _, step, _ in many.values())
    by_step = {each["step"]: each for each in home["steps"]}
    assert {step: each["count"] for step, each in by_step.items()} == direct
    assert sum(direct.values()) == home["total"] == len(many)
    for step, each in by_step.items():
        rows = every(client, step=step)
        assert len(rows) == each["count"], step
        assert {row["step"] for row in rows} == {step}
        assert {row["acts"] for row in rows} == {each["acts"]}
    for acts in Acts:
        assert len(every(client, acts=acts.value)) == sum(
            each["count"] for each in home["steps"] if each["acts"] == acts
        )

    stopped = [(made, problems) for made, step, problems in many.values() if step in STOPPED]
    kinds = Counter(kind for _, problems in stopped for kind in problems)
    assert home["stopped"]["count"] == len(stopped)
    named = home["problems"]
    assert 1 < len(named) <= 8
    for each in named[:7]:
        [kind] = each["problems"]
        assert each["count"] == kinds[StoppedBy(kind)] == len(every(client, problem=kind))
    counts = [each["count"] for each in named[:7]]
    assert counts == sorted(counts, reverse=True)
    rest = named[7]
    shown = {each["problems"][0] for each in named[:7]}
    assert set(rest["problems"]) == {str(kind) for kind in kinds} - shown
    either = sum(bool(problems & set(rest["problems"])) for _, problems in stopped)
    assert rest["count"] == either == len(every(client, problem=rest["problems"]))

    certain = [made for made, _ in stopped if made.checked and not made.unsure]
    sums: dict[str, Decimal] = defaultdict(Decimal)
    for made in certain:
        sums[made.currency or ""] += Decimal(made.total or 0)
    assert {t["currency"]: Decimal(t["amount"]) for t in home["stopped"]["totals"]} == sums
    assert len(sums) == 2
    assert home["stopped"]["without_total"] == len(stopped) - len(certain) > 0

    for name, statuses in (("needs_choice", ["conflict"]), ("not_written", ["failed"])):
        ours = [made for made, _, _ in many.values() if made.sheet in statuses]
        assert home["sheet"][name] == len(ours) == len(every(client, sheet=name)) > 0


def test_the_oldest_invoices_are_those_of_the_role(
    many: dict[str, tuple[Made, Step, set[Any]]], seen_by: Callable[[str], TestClient]
) -> None:
    for role, acts in (("clerk", Acts.AP_EXECUTIVE), ("manager", Acts.FINANCE_MANAGER)):
        client = seen_by(role)
        shown = client.get(HOME).json()["oldest"]
        whole = every(client, acts=acts.value, sort="oldest")
        assert shown == whole[:5] and len(whole) > 5
        assert [row["created_at"] for row in whole] == sorted(row["created_at"] for row in whole)
    assert seen_by("admin").get(HOME).json()["oldest"] == []


def test_a_client_app_gets_home_without_a_role(
    app: FastAPI, client: TestClient, org: UUID, owner_engine: Engine, use_key: Any
) -> None:
    add_invoices(owner_engine, org, [Made()])
    use_key(org)
    home = client.get(HOME, headers=as_app()).json()
    assert (home["total"], home["oldest"]) == (1, [])


def test_an_empty_home(seen_by: Callable[[str], TestClient]) -> None:
    home = seen_by("clerk").get(HOME).json()
    assert (home["total"], home["problems"], home["oldest"], home["sheet"]) == (0, [], [], None)
    assert home["stopped"] == {"count": 0, "totals": [], "without_total": 0}
    assert len(home["steps"]) == 10


def test_a_tracker_without_problems_is_shown_with_zeros(
    owner_engine: Engine, org: UUID, users: dict[Role, UUID], seen_by: Callable[[str], TestClient]
) -> None:
    with Session(owner_engine) as db, db.begin():
        add_tracker(db, org, users[Role.ADMIN])
    assert seen_by("clerk").get(HOME).json()["sheet"] == {"needs_choice": 0, "not_written": 0}


def test_if_one_part_of_home_fails_the_rest_stays(
    many: Any, seen_by: Callable[[str], TestClient], monkeypatch: pytest.MonkeyPatch,
    owner_engine: Engine,
) -> None:  # fmt: skip
    from mizan import home as home_module

    def broken(db: Session, *_: Any) -> None:
        db.execute(text("SELECT * FROM no_such_table"))

    monkeypatch.setattr(home_module, "_sheet", broken)
    home = seen_by("clerk").get(HOME).json()
    assert (home["failed"], home["sheet"], home["total"]) == (["sheet"], None, len(many))
    assert len(home["oldest"]) == 5
    with owner_engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM error_events")) == 1


def test_other_code_needs_no_route(app: FastAPI, many: Any, org: UUID) -> None:
    with Session(app.state.engine) as db:
        scope_to_org(db, org)
        found, _ = listing.page(db, Filters(acts=Acts.FINANCE_MANAGER), sort=Sort.OLDEST, limit=3)
        assert [each.document.id for each in found] == [
            each.document.id for each in oldest_of(db, Acts.FINANCE_MANAGER)[:3]
        ]


# ---- The list ----


def test_filters_work_together(many: Any, seen_by: Callable[[str], TestClient]) -> None:
    client = seen_by("manager")
    everything = every(client)
    [vendor] = {row["vendor"] for row in everything if row["vendor"] == "Beta"}
    vendor_id = next(
        each["id"] for each in client.get(f"{LIST}/vendors").json()["items"]
        if each["name"] == vendor
    )  # fmt: skip
    for sort in ("newest", "oldest", "vendor"):
        rows = every(client, limit=1, vendor_id=vendor_id, acts="finance_manager", problem="price",
                     q="inv-", sort=sort)  # fmt: skip
        assert {row["id"] for row in rows} == {
            row["id"] for row in everything
            if row["vendor"] == "Beta" and row["acts"] == "finance_manager"
            and "price" in {str(p) for p in many[_name(many, row)][2]}
        }  # fmt: skip
        assert len(rows) > 0
    assert every(client, step="clear", problem="price") == []


def _name(many: Any, row: Any) -> str:
    return next(
        str(name) for name, each in many.items() if each[0].number == row["document_number"]
    )


def test_the_counts_are_the_lengths_of_their_lists(
    many: Any, owner_engine: Engine, org: UUID, seen_by: Callable[[str], TestClient]
) -> None:
    client = seen_by("clerk")
    others = [Made(doc_type=kind, number=f"{kind}-{n}") for kind in ("purchase_order",
              "goods_receipt") for n in range(3)]  # fmt: skip
    add_invoices(owner_engine, org, others)
    vendors = [each["id"] for each in client.get(f"{LIST}/vendors").json()["items"]]
    for kept in ({}, {"q": "inv-1"}, {"vendor_id": vendors[0]}, {"vendor_id": "none"},
                 {"q": "inv", "vendor_id": vendors[1]}):  # fmt: skip
        counts = client.get(f"{LIST}/counts", params={**kept, "step": "clear"}).json()
        assert counts["all"] == len(every(client, **kept))
        types = {each["doc_type"]: each["count"] for each in counts["types"]}
        assert [*types] == ["invoice", "purchase_order", "goods_receipt"]
        for kind, n in types.items():
            assert n == len(every(client, doc_type=kind, **kept))
        for each in counts["steps"]:
            assert each["count"] == len(every(client, step=each["step"], **kept))
    counts = client.get(f"{LIST}/counts", params={"problem": "price"}).json()
    for each in counts["steps"]:
        assert each["count"] == len(every(client, step=each["step"], problem="price"))
    assert sum(each["count"] for each in counts["steps"]) == len(every(client, problem="price"))


def test_a_credit_note_has_a_count_only_if_there_is_one(
    owner_engine: Engine, org: UUID, seen_by: Callable[[str], TestClient]
) -> None:
    client = seen_by("clerk")
    add_invoices(owner_engine, org, [Made(doc_type="credit_note"), Made()])
    types = [each["doc_type"] for each in client.get(f"{LIST}/counts").json()["types"]]
    assert types[-1] == "credit_note"
    # Also when the search finds none of them, so that the tab doesn't come and go.
    [note] = [
        each for each in client.get(f"{LIST}/counts", params={"q": "nothing"}).json()["types"]
        if each["doc_type"] == "credit_note"
    ]  # fmt: skip
    assert note["count"] == 0


def test_an_invoice_row_says_what_stops_it(
    owner_engine: Engine, org: UUID, seen_by: Callable[[str], TestClient]
) -> None:
    vendor = add_vendor(owner_engine, org, "Linked Ltd.")
    add_invoices(
        owner_engine, org,
        [Made([PRICE, VALUE], order="PO-7", total="12.50", vendor=vendor, vendor_name="LINKED")],
    )  # fmt: skip
    [row] = every(seen_by("clerk"))
    shown = ("vendor", "vendor_name", "order_number", "total", "currency", "step", "acts",
             "problem", "outcome")  # fmt: skip
    assert [row[name] for name in shown] == [
        "Linked Ltd.", "LINKED", "PO-7", "12.50", "INR", "check_values", "ap_executive", "value",
        "MISMATCH",
    ]  # fmt: skip


# ---- Sorting ----


@pytest.mark.parametrize("sort", ["newest", "oldest", "vendor"])
@pytest.mark.parametrize("limit", [1, 3, 7])
def test_no_row_comes_twice_or_is_missing(
    owner_engine: Engine, org: UUID, seen_by: Callable[[str], TestClient], sort: str, limit: int
) -> None:
    same = add_vendor(owner_engine, org, "Same")
    made = [
        *(Made(vendor=same, vendor_name=f"printed {n}") for n in range(4)),  # one name, one time
        *(Made(vendor=None, vendor_name="same", at=NOON + timedelta(hours=n)) for n in range(3)),
        *(Made(vendor=None, vendor_name=None) for _ in range(4)),
        Made(vendor=None, vendor_name=None, at=NOON + timedelta(hours=1)),
        Made(vendor=None, vendor_name="Ärger | & Söhne " + "x" * 200),
        Made(vendor=None, vendor_name="alpha"),
        Made(vendor=None, vendor_name="Zeta"),
    ]
    ids = add_invoices(owner_engine, org, made)
    rows = every(seen_by("clerk"), limit=limit, sort=sort)
    assert len(rows) == len(ids) and {row["id"] for row in rows} == {*ids}
    times = [row["created_at"] for row in rows]
    if sort == "newest":
        assert times == sorted(times, reverse=True)
    elif sort == "oldest":
        assert times == sorted(times)
    else:
        names = [row["vendor"] and row["vendor"].lower() for row in rows]
        assert names[0] == "alpha" and names[-5:] == [None] * 5
        assert None not in names[:-5]
        start = names.index("same")
        assert names[start : start + 7] == ["same"] * 7
        assert times[start : start + 7] == sorted(times[start : start + 7], reverse=True)


def test_a_cursor_of_another_sort_is_refused(
    owner_engine: Engine, org: UUID, seen_by: Callable[[str], TestClient]
) -> None:
    client = seen_by("clerk")
    add_invoices(owner_engine, org, [Made() for _ in range(3)])
    sorts = ("newest", "oldest", "vendor")
    for made_for in sorts:
        cursor = client.get(LIST, params={"limit": 1, "sort": made_for}).json()["next_cursor"]
        for used_for in sorts:
            answer = client.get(LIST, params={"sort": used_for, "cursor": cursor})
            assert answer.status_code == (200 if made_for == used_for else 422)
            if made_for != used_for:
                assert answer.json()["error"]["code"] == "invalid_cursor"


# ---- Vendors ----


def test_vendors_to_choose_from(
    owner_engine: Engine, org: UUID, seen_by: Callable[[str], TestClient]
) -> None:
    beta, alpha = (add_vendor(owner_engine, org, name) for name in ("beta", "Alpha"))
    add_vendor(owner_engine, org, "Without documents")
    add_invoices(owner_engine, org, [
        Made(vendor=beta, vendor_name="BETA LTD"), Made(vendor=beta, vendor_name="Beta Limited"),
        Made(vendor=alpha), Made(vendor=None, vendor_name="beta"),
    ])  # fmt: skip
    client = seen_by("clerk")
    assert client.get(f"{LIST}/vendors").json()["items"] == [
        {"id": str(alpha), "name": "Alpha"}, {"id": str(beta), "name": "beta"}
    ]  # fmt: skip
    assert len(every(client, vendor_id=str(beta))) == 2  # two spellings of one company
    [unknown] = every(client, vendor_id="none")
    assert unknown["vendor_name"] == "beta"


# ---- Another client ----


def test_another_client_is_never_counted_or_named(
    owner_engine: Engine, org: UUID, other: UUID, seen_by: Callable[[str], TestClient]
) -> None:
    theirs = add_vendor(owner_engine, other, "Their secret vendor")
    add_invoices(owner_engine, other, [Made([PRICE], vendor=theirs, vendor_name="Theirs")])
    client = seen_by("manager")
    assert client.get(HOME).json()["total"] == 0
    answer = client.get(LIST, params={"vendor_id": str(theirs)})
    assert answer.status_code == 200
    assert answer.json() == {"items": [], "next_cursor": None, "total": 0}
    assert client.get(f"{LIST}/vendors").json()["items"] == []
    counts = client.get(f"{LIST}/counts", params={"vendor_id": str(theirs)}).json()
    assert counts["all"] == 0 and all(each["count"] == 0 for each in counts["steps"])
    stranger = seen_by("stranger")
    assert stranger.get(HOME).json()["total"] == 1 == len(every(stranger, vendor_id=str(theirs)))


@pytest.mark.parametrize(
    "params",
    [{"acts": "me"}, {"step": "x"}, {"problem": "x"}, {"vendor_id": "x"}, {"sort": "x"},
     {"sheet": "x"}],
    ids=str,
)  # fmt: skip
def test_bad_filters_are_422(seen_by: Callable[[str], TestClient], params: dict[str, str]) -> None:
    assert seen_by("clerk").get(LIST, params=params).status_code == 422


# ---- Speed ----


def test_the_number_of_queries_does_not_grow(
    app: FastAPI, owner_engine: Engine, org: UUID, seen_by: Callable[[str], TestClient]
) -> None:
    client = seen_by("manager")
    asked: list[str] = []
    event.listen(app.state.engine, "before_cursor_execute", lambda *a: asked.append(a[2]))

    def queries() -> list[int]:
        counted = []
        for path in (HOME, LIST, f"{LIST}?acts=finance_manager&sort=vendor", f"{LIST}/counts"):
            asked.clear()
            assert client.get(path).status_code == 200
            counted.append(len(asked))
        return counted

    kinds: Sequence[Made] = [made for made, _, _ in EXAMPLES.values()]
    add_invoices(owner_engine, org, kinds)
    few = queries()
    add_invoices(owner_engine, org, [*kinds, *kinds, *kinds])
    assert queries() == few
