"""Writing a decision to the tracker (docs/SHEETS_SYNC.md §3.4, §3.5 and §5)."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import httpx2
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError

from mizan import worker
from mizan.ai import Ai
from mizan.logging import configure_logging
from tests.conftest import csrf
from tests.google import SECRETS, FakeGoogle
from tests.sheet import HEADERS
from tests.test_decisions import decide, manager, org, read, result  # noqa: F401 - fixtures
from tests.test_documents import URL, clerk, count, error_code  # noqa: F401 - fixtures
from tests.test_google_connection import admin, browser, connect, fake, shown  # noqa: F401
from tests.test_isolation import add_org, add_user
from tests.test_tracker import (  # noqa: F401 - fixtures
    TRACKER,
    connected,
    link,
    prepare,
    printed,
    ready,
    row,
    send,
)
from tests.test_vendors import confirmed

pytestmark = pytest.mark.usefixtures("users")
# ruff: noqa: F811 - fixtures of other modules

OPEN, READ, WRITE, APPEND = "sheets.open", "sheets.read", "sheets.write", "sheets.append"
DOWN: Any = (503, {})


def work(app: FastAPI, fake: FakeGoogle) -> None:
    """The worker, until nothing is left. It doesn't wait between two attempts."""
    engine = app.state.engine
    types = worker.job_types(Ai(), fake.google)
    while True:
        with engine.begin() as conn:
            conn.execute(text("UPDATE jobs SET run_after = now() WHERE status = 'queued'"))
        if not worker.run_once(engine, types):
            return


def sync(client: TestClient, invoice: str) -> Any:
    return result(client, invoice)["sync"]


def seen(client: TestClient, invoice: str) -> tuple[str, str | None]:
    found = sync(client, invoice)
    return found["status"], found["reason"]


@pytest.fixture
def invoice(app: FastAPI, org: UUID) -> str:
    """D04: 120 invoiced, 100 accepted."""
    return read(app, org, "D04/po", "D04/grn-1", "D04/invoice")


@pytest.fixture
def linked(ready: TestClient, fake: FakeGoogle, invoice: str) -> str:
    """The invoice stands in row 3 of the tracker, between two others."""
    fake.tab.grid += [
        row("Somebody", "S-1", status="Open"),
        row(*printed(ready, invoice)),
        row("Another", "A-1", status="Paid"),
    ]
    assert link(ready)["linked"] == 1
    return invoice


def retry(client: TestClient, invoice: str) -> Any:
    return client.post(f"{URL}/{invoice}/sync/retry", headers=csrf(client))


def resolve(client: TestClient, invoice: str, choice: str, attempt: int | None = None) -> Any:
    body = {"choice": choice, "attempt": attempt or sync(client, invoice)["attempt"]}
    return client.post(f"{URL}/{invoice}/sync/resolve", json=body, headers=csrf(client))


# ---- The row is updated ----


def test_only_the_allowed_cells_are_written(
    app: FastAPI, manager: TestClient, fake: FakeGoogle, linked: str, owner_engine: Engine
) -> None:
    before = [list(cells) for cells in fake.tab.grid]
    assert decide(manager, linked).status_code == 201
    assert seen(manager, linked) == ("queued", None)
    assert fake.tab.grid == before  # the decision didn't wait for Google
    work(app, fake)
    assert seen(manager, linked) == ("written", None)
    assert fake.tab.cell(3, "Status") == "Rejected"
    assert fake.tab.cell(3, "Resolution") == "Rejected: Billed 20 too many"
    assert fake.tab.cell(3, "Decided by") == result(manager, linked)["decisions"][0]["decided_by"]
    assert str(datetime.now(UTC).year) in fake.tab.cell(3, "Decided at")
    for column in (5, 8, 9, 10):
        before[2][column] = fake.tab.grid[2][column]
    assert fake.tab.grid == before
    with owner_engine.connect() as conn:
        actions = conn.scalars(text("SELECT action FROM audit_events")).all()
    assert actions.count("tracker.written") == 1


@pytest.mark.parametrize(
    ("body", "status", "resolution"),
    [
        ({"decision": "hold", "reason": "Ask first"}, "On hold", "On hold: Ask first"),
        ({"decision": "approve_as_invoiced", "reason": "Agreed"}, "Approved", "Approved: Agreed"),
        (
            {"decision": "approve_with_adjustment", "reason": None, "approved_amount": "100.50",
             "reason_code": "qty_short_received", "basis": "Pay for\n100"},
            "Approved with adjustment",
            "Approved with adjustment: INR 100.50. Pay for 100",
        ),
    ],
)  # fmt: skip
def test_each_decision_in_words(
    app: FastAPI, manager: TestClient, fake: FakeGoogle, linked: str, body: Any, status: str,
    resolution: str, owner_engine: Engine,
) -> None:  # fmt: skip
    confirmed(app, manager, linked)
    with owner_engine.begin() as conn:  # by somebody else, who may not decide this one
        conn.execute(
            text("UPDATE vendors SET confirmed_by = (SELECT id FROM users WHERE role = 'admin')")
        )
    done = decide(manager, linked, **body)
    assert done.status_code == 201, done.text
    work(app, fake)
    assert fake.tab.cell(3, "Status") == status
    assert fake.tab.cell(3, "Resolution") == resolution


def test_a_cleared_invoice_gets_a_new_row(
    app: FastAPI, org: UUID, ready: TestClient, manager: TestClient, clerk: TestClient,
    fake: FakeGoogle, owner_engine: Engine,
) -> None:  # fmt: skip
    """It was never in the tracker. The row goes below the table, not below a note under it."""
    clean = read(app, org, "D01/po", "D01/grn-1", "D01/invoice")
    confirmed(app, manager, clean)
    fake.tab.grid += [row("Somebody", "S-1"), [], ["", "", "", "a note far below"]]
    done = decide(clerk, clean, decision="cleared", reason=None)
    assert done.status_code == 201, done.text
    work(app, fake)
    assert seen(clerk, clean) == ("written", None)
    vendor, number, order = printed(ready, clean)
    assert fake.tab.grid[2][:6] == [vendor, number, order, "", "", "Cleared"]
    with owner_engine.connect() as conn:
        key, by_mizan = conn.execute(
            text("SELECT case_id::text, created_by_mizan FROM tracker_rows")
        ).one()
    assert (fake.tab.cell(3, "mizan_case_id"), by_mizan) == (key, True)
    assert fake.tab.grid[4] == ["", "", "", "a note far below"]


def test_a_row_that_nobody_linked_yet_is_used_and_not_doubled(
    app: FastAPI, ready: TestClient, manager: TestClient, fake: FakeGoogle, invoice: str
) -> None:
    fake.tab.grid.append(row(*printed(ready, invoice)))
    decide(manager, invoice)
    work(app, fake)
    assert (len(fake.tab.grid), fake.tab.cell(2, "Status")) == (2, "Rejected")
    assert fake.tab.cell(2, "mizan_case_id")
    assert fake.count(APPEND) == 0


def test_two_rows_that_fit_are_left_alone(
    app: FastAPI, ready: TestClient, manager: TestClient, fake: FakeGoogle, invoice: str
) -> None:
    fake.tab.grid += [row(*printed(ready, invoice)), row(*printed(ready, invoice))]
    decide(manager, invoice)
    work(app, fake)
    assert seen(manager, invoice) == ("failed", "row_unclear")
    assert fake.count(WRITE) + fake.count(APPEND) == 0


@pytest.mark.parametrize("start", ["=IMPORTXML(1)", "+1", "-1", "@SUM(A1)"])
def test_a_formula_arrives_as_plain_text(
    app: FastAPI, ready: TestClient, manager: TestClient, fake: FakeGoogle, invoice: str,
    owner_engine: Engine, start: str,
) -> None:  # fmt: skip
    """In a reason, and as the first letters of a name, both in an update and in a new row."""
    with owner_engine.begin() as conn:
        conn.execute(text("UPDATE users SET display_name = :name"), {"name": start})
        conn.execute(text("UPDATE invoices SET vendor_name = :name"), {"name": start})
    decide(manager, invoice, decision="hold", reason=start)
    work(app, fake)
    assert fake.tab.cell(2, "Vendor") == start
    assert fake.tab.cell(2, "Decided by") == start
    decide(manager, invoice, reason=start)
    work(app, fake)
    assert fake.tab.cell(2, "Decided by") == start
    assert fake.tab.cell(2, "Resolution") == f"Rejected: {start}"
    options = [sent for sent in fake.sent if "valueInputOption" in sent]
    assert all(sent["valueInputOption"] == "RAW" for sent in options)


# ---- What a person did in the sheet ----


def test_a_moved_row_is_found_by_its_key(
    app: FastAPI, manager: TestClient, fake: FakeGoogle, linked: str
) -> None:
    fake.tab.grid[1:] = reversed(fake.tab.grid[1:])
    fake.tab.grid.insert(1, row("New on top", "N-1"))
    decide(manager, linked)
    work(app, fake)
    assert [cells[5] for cells in fake.tab.grid[1:]] == ["Pending", "Paid", "Rejected", "Open"]


def test_a_sort_that_left_the_hidden_key_behind_is_noticed(
    app: FastAPI, ready: TestClient, manager: TestClient, fake: FakeGoogle, linked: str
) -> None:
    """A person sorted only the columns that they see, so the key now stands beside another
    invoice."""
    rows = fake.tab.grid
    rows[2][:11], rows[3][:11] = rows[3][:11], rows[2][:11]
    before = [list(cells) for cells in rows]
    decide(manager, linked)
    work(app, fake)
    assert (seen(manager, linked), fake.tab.grid) == (("failed", "row_differs"), before)
    assert link(ready)["unclear_rows"] == [3, 4]  # the invoice, and its key


def test_a_renamed_tab_is_still_the_same_tab(
    app: FastAPI, manager: TestClient, fake: FakeGoogle, linked: str
) -> None:
    fake.tab.title = "2027"
    decide(manager, linked)
    work(app, fake)
    assert (seen(manager, linked)[0], fake.tab.cell(3, "Status")) == ("written", "Rejected")


def test_a_cell_that_a_person_changed_is_never_written_over(
    app: FastAPI, manager: TestClient, fake: FakeGoogle, linked: str
) -> None:
    fake.tab.person_types(3, "Status", "Paid by cheque")
    decide(manager, linked)
    before = [list(cells) for cells in fake.tab.grid]
    work(app, fake)
    assert sync(manager, linked)["conflicts"] == [
        {"column": "Status", "in_tracker": "Paid by cheque", "from_mizan": "Rejected"}
    ]
    assert seen(manager, linked)[0] == "conflict"
    assert fake.tab.grid == before  # also not the other cells


@pytest.mark.parametrize(
    ("choice", "status"), [("keep_tracker", "Paid by cheque"), ("use_mizan", "Rejected")]
)
def test_a_person_chooses(
    app: FastAPI, manager: TestClient, clerk: TestClient, fake: FakeGoogle, linked: str,
    owner_engine: Engine, choice: str, status: str,
) -> None:  # fmt: skip
    fake.tab.person_types(3, "Status", "Paid by cheque")
    decide(manager, linked)
    work(app, fake)
    assert resolve(clerk, linked, choice).status_code == 202
    work(app, fake)
    assert seen(clerk, linked)[0] == "written"
    assert fake.tab.cell(3, "Status") == status
    assert fake.tab.cell(3, "Resolution") == "Rejected: Billed 20 too many"
    with owner_engine.connect() as conn:
        chosen = conn.scalars(
            text(
                "SELECT after ->> 'choice' FROM audit_events"
                " WHERE action = 'tracker.conflict_resolved' AND actor_user_id IS NOT NULL"
            )
        ).all()
    assert chosen == [choice]


def test_a_choice_counts_only_for_the_values_that_were_shown(
    app: FastAPI, manager: TestClient, fake: FakeGoogle, linked: str
) -> None:
    fake.tab.person_types(3, "Status", "Paid by cheque")
    decide(manager, linked)
    work(app, fake)
    shown_first = sync(manager, linked)["attempt"]
    fake.tab.person_types(3, "Status", "Paid by card")
    assert resolve(manager, linked, "use_mizan").status_code == 202
    work(app, fake)
    assert seen(manager, linked)[0] == "conflict"
    assert sync(manager, linked)["conflicts"][0]["in_tracker"] == "Paid by card"
    assert fake.tab.cell(3, "Status") == "Paid by card"
    late = resolve(manager, linked, "use_mizan", attempt=shown_first)
    assert (late.status_code, error_code(late)) == (409, "sync_changed")
    wrong = resolve(manager, linked, "add_again")
    assert (wrong.status_code, error_code(wrong)) == (409, "sync_changed")


def test_a_later_decision_replaces_what_mizan_wrote(
    app: FastAPI, manager: TestClient, fake: FakeGoogle, linked: str
) -> None:
    decide(manager, linked, decision="hold", reason="Ask first")
    work(app, fake)
    assert fake.tab.cell(3, "Status") == "On hold"
    decide(manager, linked)
    work(app, fake)
    assert seen(manager, linked) == ("written", None)
    assert fake.tab.cell(3, "Status") == "Rejected"


def test_two_quick_decisions_write_only_the_later_one(
    app: FastAPI, manager: TestClient, fake: FakeGoogle, linked: str, owner_engine: Engine
) -> None:
    decide(manager, linked, decision="hold", reason="Ask first")
    decide(manager, linked)
    work(app, fake)
    assert fake.count(WRITE) == 2  # the link's, and one more
    assert fake.tab.cell(3, "Status") == "Rejected"
    with owner_engine.connect() as conn:
        states = conn.scalars(text("SELECT status FROM sheet_sync_records ORDER BY created_at"))
        assert states.all() == ["superseded", "written"]


def test_a_deleted_row_is_not_made_again(
    app: FastAPI, manager: TestClient, fake: FakeGoogle, linked: str
) -> None:
    del fake.tab.grid[2]
    before = [list(cells) for cells in fake.tab.grid]
    decide(manager, linked)
    work(app, fake)
    assert seen(manager, linked)[0] == "row_missing"
    assert fake.tab.grid == before
    assert resolve(manager, linked, "leave_out").status_code == 202
    work(app, fake)
    assert (seen(manager, linked)[0], fake.tab.grid) == ("left_out", before)


def test_a_deleted_row_is_added_again_if_a_person_wants_it(
    app: FastAPI, manager: TestClient, fake: FakeGoogle, linked: str
) -> None:
    del fake.tab.grid[2]
    decide(manager, linked)
    work(app, fake)
    assert resolve(manager, linked, "add_again").status_code == 202
    work(app, fake)
    assert seen(manager, linked)[0] == "written"
    assert (len(fake.tab.grid), fake.tab.cell(4, "Status")) == (4, "Rejected")


def test_a_copied_row_is_not_guessed(
    app: FastAPI, manager: TestClient, fake: FakeGoogle, linked: str
) -> None:
    fake.tab.grid.append(list(fake.tab.grid[2]))
    decide(manager, linked)
    work(app, fake)
    assert seen(manager, linked) == ("failed", "key_twice")
    fake.tab.grid.pop()
    assert retry(manager, linked).status_code == 202
    work(app, fake)
    assert seen(manager, linked)[0] == "written"


def test_a_changed_header_pauses_everything(
    app: FastAPI, ready: TestClient, manager: TestClient, fake: FakeGoogle, linked: str
) -> None:
    fake.tab.grid[0][5] = "State"
    before = [list(cells) for cells in fake.tab.grid]
    decide(manager, linked)
    work(app, fake)
    assert (seen(manager, linked)[0], fake.tab.grid) == ("paused", before)
    assert ready.get(TRACKER).json()["state"] == "paused"
    fake.tab.grid[0] = [*fake.tab.grid[0][:5], "Status", *fake.tab.grid[0][6:]]
    assert prepare(ready).status_code == 200
    assert send(ready, f"{TRACKER}/send-missing").json() == {"queued": 1}
    work(app, fake)
    assert fake.tab.cell(3, "Status") == "Rejected"


# ---- Google fails ----


@pytest.mark.parametrize(
    "failure", [429, 500, 503, httpx2.ReadTimeout("x"), httpx2.ConnectError("x")]
)
def test_two_failures_then_success(
    app: FastAPI, manager: TestClient, fake: FakeGoogle, linked: str, failure: Any
) -> None:
    decide(manager, linked)
    fake.failures = [failure, failure]
    work(app, fake)
    assert (seen(manager, linked), fake.tab.cell(3, "Status")) == (("written", None), "Rejected")


def test_after_five_attempts_it_has_failed_and_retry_works(
    app: FastAPI, manager: TestClient, fake: FakeGoogle, linked: str
) -> None:
    assert decide(manager, linked).status_code == 201
    engine, types = app.state.engine, worker.job_types(Ai(), fake.google)
    fake.failures = [429] * 6
    assert worker.run_once(engine, types)
    assert seen(manager, linked) == ("queued", "google_unavailable")  # the reason, meanwhile
    work(app, fake)
    assert seen(manager, linked) == ("failed", "google_unavailable")
    assert len(fake.failures) == 1
    assert result(manager, linked)["case"]["status"] == "decided"
    fake.failures = []
    assert retry(manager, linked).status_code == 202
    again = retry(manager, linked)
    assert (again.status_code, error_code(again)) == (409, "nothing_to_retry")
    work(app, fake)
    assert seen(manager, linked) == ("written", None)


@pytest.mark.parametrize("is_new", [False, True])
def test_a_lost_answer_writes_nothing_twice(
    app: FastAPI, ready: TestClient, manager: TestClient, fake: FakeGoogle, invoice: str,
    is_new: bool,
) -> None:  # fmt: skip
    if not is_new:
        fake.tab.grid.append(row(*printed(ready, invoice)))
        link(ready)
    writes = fake.count(WRITE)
    fake.lose_response_of = APPEND if is_new else WRITE
    decide(manager, invoice)
    work(app, fake)
    assert (seen(manager, invoice), len(fake.tab.grid)) == (("written", None), 2)
    assert fake.tab.cell(2, "Status") == "Rejected"
    assert (fake.count(APPEND), fake.count(WRITE) - writes) == ((1, 0) if is_new else (0, 1))


def test_what_a_person_types_after_a_lost_answer_is_kept(
    app: FastAPI, manager: TestClient, ready: TestClient, fake: FakeGoogle, invoice: str
) -> None:
    fake.lose_response_of = APPEND
    decide(manager, invoice)
    assert worker.run_once(app.state.engine, worker.job_types(Ai(), fake.google))
    fake.tab.person_types(2, "Status", "Closed by Ravi")
    work(app, fake)
    assert (seen(manager, invoice)[0], fake.tab.cell(2, "Status")) == ("conflict", "Closed by Ravi")


def test_an_expired_token_is_renewed_once(
    app: FastAPI, manager: TestClient, fake: FakeGoogle, linked: str
) -> None:
    decide(manager, linked)
    fake.failures = [None, 401]  # the token, then the first call with it
    work(app, fake)
    assert seen(manager, linked) == ("written", None)


def test_a_permission_that_has_ended(
    app: FastAPI, ready: TestClient, manager: TestClient, fake: FakeGoogle, linked: str
) -> None:
    fake.is_withdrawn = True
    assert decide(manager, linked).status_code == 201
    work(app, fake)
    assert seen(manager, linked)[0] == "needs_reconnect"
    assert shown(ready)["state"] == "needs_reconnect"
    connect(ready)
    assert ready.get(TRACKER).json()["missing_decisions"] == 1
    assert send(ready, f"{TRACKER}/send-missing").json() == {"queued": 1}
    work(app, fake)
    assert fake.tab.cell(3, "Status") == "Rejected"


def test_a_tracker_that_mizan_can_no_longer_open(
    app: FastAPI, manager: TestClient, fake: FakeGoogle, linked: str
) -> None:
    fake.can_open = False
    decide(manager, linked)
    calls = len(fake.calls)
    work(app, fake)
    assert seen(manager, linked) == ("failed", "tracker_unreachable")
    assert len(fake.calls) - calls == 2  # the token and one try


# ---- Without a connection, and sending what is missing ----


def test_decisions_work_without_a_connection_and_are_sent_later(
    app: FastAPI, admin: TestClient, manager: TestClient, fake: FakeGoogle, invoice: str,
    owner_engine: Engine,
) -> None:  # fmt: skip
    assert decide(manager, invoice, decision="hold", reason="Ask first").status_code == 201
    assert decide(manager, invoice).status_code == 201
    assert sync(manager, invoice) is None
    assert count(owner_engine, "sheet_sync_records") == 0
    none = send(admin, f"{TRACKER}/send-missing")
    assert (none.status_code, error_code(none)) == (409, "no_tracker")
    connect(admin)
    assert prepare(admin).status_code == 200
    assert admin.get(TRACKER).json()["missing_decisions"] == 1
    assert send(admin, f"{TRACKER}/send-missing").json() == {"queued": 1}
    assert send(admin, f"{TRACKER}/send-missing").json() == {"queued": 0}
    work(app, fake)
    assert admin.get(TRACKER).json()["missing_decisions"] == 0
    assert (len(fake.tab.grid), fake.tab.cell(2, "Status")) == (2, "Rejected")


def test_disconnecting_stops_the_writing_and_not_the_decisions(
    app: FastAPI, ready: TestClient, manager: TestClient, fake: FakeGoogle, linked: str
) -> None:
    assert send(ready, "/api/v1/integrations/google/disconnect").status_code == 200
    calls = len(fake.calls)
    assert decide(manager, linked).status_code == 201
    work(app, fake)
    assert (sync(manager, linked), len(fake.calls)) == (None, calls)


# ---- Nothing without a decision, nothing twice, nothing across clients ----


def test_the_database_refuses_a_write_without_a_decision(linked: str, owner_engine: Engine) -> None:
    insert = (
        "INSERT INTO sheet_sync_records (org_id, connection_id, case_id, decision_id)"
        " SELECT org_id, connection_id, case_id, {} FROM tracker_rows"
    )
    for decision in ("NULL", f"'{uuid4()}'"):
        with pytest.raises(IntegrityError), owner_engine.begin() as conn:
            conn.execute(text(insert.format(decision)))


def test_a_decision_and_its_write_are_saved_together(
    app: FastAPI, manager: TestClient, linked: str, owner_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    def broken(*_: object, **__: object) -> None:
        raise RuntimeError

    monkeypatch.setattr("mizan.sync.jobs.enqueue", broken)
    assert decide(manager, linked).status_code == 500
    assert count(owner_engine, "approvals") == count(owner_engine, "sheet_sync_records") == 0


def test_two_workers_with_the_same_job_add_one_row(
    app: FastAPI, manager: TestClient, ready: TestClient, fake: FakeGoogle, invoice: str,
    owner_engine: Engine,
) -> None:  # fmt: skip
    """The first one is slow, so its lease runs out while Google is writing."""
    decide(manager, invoice)
    engine, types = app.state.engine, worker.job_types(Ai(), fake.google)
    with ThreadPoolExecutor() as pool:
        second: list[Any] = []

        def before(operation: str) -> None:
            if operation == APPEND and not second:
                with owner_engine.begin() as conn:
                    conn.execute(text("UPDATE jobs SET locked_until = now() - interval '1 min'"
                                      " WHERE status = 'running'"))  # fmt: skip
                second.append(pool.submit(worker.run_once, engine, types))

        fake.before = before
        assert worker.run_once(engine, types)
        assert second[0].result(timeout=30)
    work(app, fake)
    assert (fake.count(APPEND), len(fake.tab.grid)) == (1, 2)
    assert seen(manager, invoice) == ("written", None)


def test_another_client_sees_and_changes_nothing(
    app: FastAPI, manager: TestClient, fake: FakeGoogle, linked: str, owner_engine: Engine
) -> None:
    fake.can_open = False
    decide(manager, linked)
    work(app, fake)
    add_user(owner_engine, add_org(owner_engine, "Riverbend"), "stranger")
    other = browser(app, "stranger")
    for done in (
        retry(other, linked),
        resolve(other, linked, "use_mizan", attempt=1),
    ):
        assert done.status_code in (403, 404)
    done = send(other, f"{TRACKER}/send-missing")
    assert (done.status_code, error_code(done)) == (409, "no_tracker")


def test_no_secret_in_a_log_or_an_answer(
    app: FastAPI, manager: TestClient, ready: TestClient, fake: FakeGoogle, linked: str,
    owner_engine: Engine, capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    configure_logging("DEBUG")
    decide(manager, linked)
    fake.failures = [401, None, 401, DOWN]
    work(app, fake)
    said = capsys.readouterr().out + str(result(manager, linked)) + ready.get(TRACKER).text
    with owner_engine.connect() as conn:
        for table in ("audit_events", "jobs", "sheet_sync_records", "integration_calls",
                      "error_events", "tracker_rows", "oauth_credentials"):  # fmt: skip
            said += str(conn.execute(text(f"SELECT row_to_json(t)::text FROM {table} t")).all())  # noqa: S608
    assert "external_call" in said
    assert [secret for secret in SECRETS if secret in said] == []
    assert HEADERS[0] not in capsys.readouterr().out
