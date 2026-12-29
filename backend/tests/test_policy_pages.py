"""The Policies page's API: list, read and search. The search itself is tested in test_search.py."""

from collections.abc import Callable, Iterator
from datetime import date
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from mizan import policy_pages
from mizan.auth import ClientApp
from mizan.logging import configure_logging
from mizan.policy import Role
from tests.conftest import as_app, csrf, log_in
from tests.embeddings import make_embedder
from tests.test_isolation import add_org, add_user
from tests.test_policies import load, work

URL = "/api/v1/policies"
SEARCH = f"{URL}/search"
TITLE = "Procurement and Invoice Matching Policy"

pytestmark = pytest.mark.usefixtures("users")


@pytest.fixture(autouse=True)
def on_the_29th(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(policy_pages, "today", lambda: date(2026, 12, 29))


@pytest.fixture
def org(owner_engine: Engine) -> UUID:
    with owner_engine.connect() as conn:
        return conn.scalars(text("SELECT id FROM orgs")).one()  # type: ignore[no-any-return]


@pytest.fixture
def clerk(app: FastAPI, client: TestClient, org: UUID) -> Iterator[TestClient]:
    """The five documents are loaded and embedded."""
    engine = app.state.engine
    load(engine, org_id=org)
    app.state.embedder, _ = make_embedder()
    work(engine, app.state.embedder)
    log_in(client, "clerk")
    yield client


def ask(client: TestClient, question: str = "price", **more: Any) -> Any:
    return client.post(SEARCH, json={"question": question, **more}, headers=csrf(client))


def listed(client: TestClient) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = client.get(URL).json()["items"]
    return items


def test_the_list_says_which_version_is_valid(clerk: TestClient) -> None:
    items = listed(clerk)
    assert [(p["title"], p["version"], p["state"]) for p in items] == [
        ("Payment Terms", 1, "valid"),
        (TITLE, 2, "valid"),
        (TITLE, 1, "old"),
        ("Supply Agreement: Udaharan Bearings Pvt. Ltd.", 1, "valid"),
        ("Vendor Communication SOP", 1, "valid"),
    ]
    assert (items[2]["valid_from"], items[2]["valid_to"]) == ("2025-04-01", "2026-03-31")
    assert items[3]["vendor"]["name"] == "Udaharan Bearings Pvt. Ltd."
    assert [p["vendor"] for p in items if p is not items[3]] == [None] * 4
    assert all(p["found_by_meaning"] for p in items)


@pytest.mark.parametrize(
    ("day", "state"),
    [(date(2026, 3, 31), "coming"), (date(2026, 4, 1), "valid"), (date(2027, 4, 1), "old")],
)
def test_the_state_changes_with_the_day(
    clerk: TestClient, monkeypatch: pytest.MonkeyPatch, day: date, state: str
) -> None:
    monkeypatch.setattr(policy_pages, "today", lambda: day)
    assert listed(clerk)[3]["state"] == state


def test_reading_one(clerk: TestClient) -> None:
    detail = clerk.get(f"{URL}/{listed(clerk)[0]['id']}").json()
    assert [s["heading"] for s in detail["sections"]][:2] == ["1. Purpose", "2. Due date"]
    assert detail["section_count"] == len(detail["sections"]) == 6
    assert detail["sections"][1]["page"] == 1
    assert "A due date is never guessed." in detail["sections"][1]["text"]


def test_a_search_uses_the_invoice_date_and_the_vendor(clerk: TestClient) -> None:
    today = ask(clerk).json()
    assert today["invoice_date"] == "2026-12-29" and not today["keyword_only"]
    assert {s["version"] for s in today["sections"] if s["title"] == TITLE} == {2}
    march = ask(clerk, invoice_date="2026-03-15").json()
    assert {(s["title"], s["version"]) for s in march["sections"]} == {(TITLE, 1)}
    assert all(s["vendor"] is None for s in today["sections"])
    vendor = listed(clerk)[3]["vendor"]
    found = ask(clerk, "price basis", vendor_id=vendor["id"]).json()["sections"]
    assert ("2. Price basis", vendor) in [(s["heading"], s["vendor"]) for s in found]


def test_nothing_suitable_and_keyword_only(app: FastAPI, clerk: TestClient) -> None:
    nothing = ask(clerk, "Who waters the plants?").json()
    assert (nothing["sections"], nothing["keyword_only"]) == ([], False)
    app.state.embedder, _ = make_embedder(fault="embedding:500")
    words = ask(clerk, "extra charges").json()
    assert words["keyword_only"]
    assert {s["found_by"] for s in words["sections"]} == {"words"}


def test_a_new_document_says_that_its_embeddings_are_missing(
    app: FastAPI, client: TestClient, org: UUID
) -> None:
    load(app.state.engine, "payment-terms.pdf", org_id=org)
    app.state.embedder, fake = make_embedder()
    log_in(client, "admin")
    assert [p["found_by_meaning"] for p in listed(client)] == [False]
    assert ask(client, "due date").json()["keyword_only"]
    assert fake.requests == []


@pytest.mark.parametrize(
    "body",
    [
        {}, {"question": ""}, {"question": "   "}, {"question": "x" * 1001},
        {"question": "a\0b"}, {"question": "x", "invoice_date": "15.03.2026"},
        {"question": "x", "vendor_id": "V04"}, {"question": "x", "org_id": str(uuid4())},
    ],
)  # fmt: skip
def test_a_wrong_search_is_refused(clerk: TestClient, body: dict[str, Any]) -> None:
    assert clerk.post(SEARCH, json=body, headers=csrf(clerk)).status_code == 422


def test_a_dangerous_question_is_only_text(clerk: TestClient, owner_engine: Engine) -> None:
    assert ask(clerk, "'; DROP TABLE text_chunks; --").status_code == 200
    assert len(listed(clerk)) == 5


def test_another_clients_policies_are_never_seen(
    app: FastAPI, clerk: TestClient, owner_engine: Engine, use_key: Callable[..., ClientApp]
) -> None:
    theirs = listed(clerk)
    vendor = theirs[3]["vendor"]["id"]
    other = add_org(owner_engine, "Other")
    add_user(owner_engine, other, "stranger", Role.CLERK)
    browser = TestClient(app)
    log_in(browser, "stranger")
    assert listed(browser) == []
    assert browser.get(f"{URL}/{theirs[0]['id']}").status_code == 404
    assert ask(browser).json()["sections"] == []
    assert ask(browser, vendor_id=vendor).status_code == 404
    use_key(other)  # a client app of the other client
    found = TestClient(app).post(SEARCH, json={"question": "price"}, headers=as_app())
    assert (found.status_code, found.json()["sections"]) == (200, [])


def test_a_client_app_may_search(
    app: FastAPI, clerk: TestClient, org: UUID, use_key: Callable[..., ClientApp]
) -> None:
    use_key(org)
    found = TestClient(app).post(SEARCH, json={"question": "price"}, headers=as_app())
    assert found.status_code == 200 and found.json()["sections"]


def test_an_unknown_policy_is_not_found(clerk: TestClient) -> None:
    assert clerk.get(f"{URL}/{uuid4()}").status_code == 404


def test_the_question_is_not_in_the_logs(
    clerk: TestClient, capsys: pytest.CaptureFixture[str]
) -> None:
    configure_logging("DEBUG")
    ask(clerk, "price of a secret supplier")
    assert "secret supplier" not in "".join(capsys.readouterr())
