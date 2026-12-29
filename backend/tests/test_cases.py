"""When a case opens, closes by itself and opens again, and the check after a new version."""

import json
from typing import Any
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session

from mizan.models import AuditEvent, Job
from mizan.reconciliation import engine as rules
from mizan.reconciliation import runs
from tests.reading import check_all
from tests.test_corrections import change, saved
from tests.test_decisions import decide, manager, org, read, result  # noqa: F401 - fixtures
from tests.test_documents import URL, clerk, stranger  # noqa: F401 - fixtures
from tests.test_vendors import confirmed

pytestmark = pytest.mark.usefixtures("users")
# ruff: noqa: F811 - fixtures of other modules

D01 = ("D01/po", "D01/grn-1", "D01/invoice")


def events(engine: Engine, action: str) -> list[Any]:
    with Session(engine) as db:
        return list(db.scalars(select(AuditEvent.after).where(AuditEvent.action == action)))


def test_confirming_the_vendor_closes_the_case_and_says_why(
    app: FastAPI, org: UUID, manager: TestClient, owner_engine: Engine
) -> None:
    invoice = read(app, org, *D01)
    before = result(manager, invoice)
    assert (before["run"]["outcome"], before["case"]["status"]) == ("NEEDS_REVIEW", "open")
    assert [r["code"] for r in before["run"]["reasons"]] == ["vendor_unconfirmed"]
    confirmed(app, manager, invoice)
    after = result(manager, invoice)
    assert after["run"]["outcome"] == "MATCHED"
    assert after["run"]["not_checked"] == []
    assert (after["case"]["status"], after["case"]["closed_because"]) == (
        "closed", ["vendor_unconfirmed"],
    )  # fmt: skip
    assert after["decisions"] == []  # nobody has approved anything
    [event] = events(owner_engine, "case.closed")
    assert event == {
        "run_id": after["run"]["id"], "outcome": "MATCHED", "was_open_for": ["vendor_unconfirmed"],
    }  # fmt: skip
    assert decide(manager, invoice, decision="hold").status_code == 201
    held = result(manager, invoice)["case"]
    assert (held["status"], held["closed_because"]) == ("open", None)


def test_a_match_within_the_limits_closes_it_too(
    app: FastAPI, org: UUID, manager: TestClient
) -> None:
    invoice = read(app, org, "D17/po", "D17/grn-1", "D17/invoice")
    confirmed(app, manager, invoice)
    found = result(manager, invoice)
    assert (found["run"]["outcome"], found["case"]["status"]) == (
        "MATCHED_WITHIN_TOLERANCE", "closed",
    )  # fmt: skip


def test_a_closed_case_opens_again_when_something_is_wrong(
    app: FastAPI, org: UUID, manager: TestClient, owner_engine: Engine
) -> None:
    invoice = read(app, org, *D01)
    confirmed(app, manager, invoice)
    saved(app, manager, invoice, change("grand_total", "99999.00"))
    found = result(manager, invoice)
    assert (found["run"]["outcome"], found["case"]["status"]) == ("MISMATCH", "open")
    assert found["case"]["closed_because"] is None
    assert len(events(owner_engine, "case.opened_again")) == 1
    assert decide(manager, invoice, decision="hold").status_code == 201


def test_a_case_with_a_real_problem_stays_open_for_a_person(
    app: FastAPI, org: UUID, manager: TestClient, owner_engine: Engine
) -> None:
    invoice = read(app, org, "D06/po", "D06/invoice")
    confirmed(app, manager, invoice)
    assert result(manager, invoice)["run"]["outcome"] == "INCOMPLETE"
    read(app, org, "D06/grn-1")
    saved(app, manager, invoice, change("grand_total"))  # one more check, which matches as well
    found = result(manager, invoice)
    assert (found["run"]["outcome"], found["case"]["status"]) == ("MATCHED", "open")
    assert events(owner_engine, "case.closed") == []


def test_a_hold_of_a_person_is_never_lifted_by_itself(
    app: FastAPI, org: UUID, manager: TestClient
) -> None:
    invoice = read(app, org, *D01)
    assert decide(manager, invoice, decision="hold").status_code == 201
    confirmed(app, manager, invoice)
    found = result(manager, invoice)
    assert (found["run"]["outcome"], found["case"]["status"]) == ("MATCHED", "open")


# ---- After a new version of the rules ----


def _as_version_2(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runs, "VERSION", "2")
    monkeypatch.setattr(runs, "NOT_BUILT", ("TOTALS", "DUPLICATE_HARD"))


def test_old_undecided_results_are_checked_again_once(
    app: FastAPI, org: UUID, manager: TestClient, owner_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    engine = app.state.engine
    with monkeypatch.context() as old:
        _as_version_2(old)
        good = read(app, org, *D01)
        rejected = read(app, org, "D04/po", "D04/grn-1", "D04/invoice")
        confirmed(app, manager, good)
        assert decide(manager, rejected).status_code == 201
        [reason] = result(manager, good)["run"]["reasons"]
        assert reason["code"] == "checks_not_built"
    before = result(manager, good)["run"]["run_no"]

    assert runs.check_old_results(engine) == 1
    assert runs.check_old_results(engine) == 0  # another worker, or a restart before it is done
    check_all(engine)
    found = result(manager, good)
    assert (found["run"]["outcome"], found["run"]["run_no"]) == ("MATCHED", before + 1)
    assert found["case"]["closed_because"] == ["checks_not_built"]
    assert result(manager, rejected)["run"]["run_no"] == 1
    assert runs.check_old_results(engine) == 0
    with Session(engine) as db:
        assert set(db.scalars(select(Job.status))) == {"done"}
    with owner_engine.connect() as conn:
        stored = conn.execute(
            text("SELECT engine_version FROM reconciliation_runs ORDER BY created_at DESC LIMIT 1")
        )
        assert stored.scalar_one() == rules.VERSION == "4"


# ---- The outcome in the document list ----


def listed(client: TestClient, **filters: str) -> dict[str, str | None]:
    response = client.get(URL, params=filters)
    assert response.status_code == 200, response.text
    return {item["id"]: item["outcome"] for item in response.json()["items"]}


def test_the_list_shows_and_filters_the_newest_outcome(
    app: FastAPI, org: UUID, manager: TestClient, stranger: TestClient
) -> None:
    good, bad = read(app, org, *D01), read(app, org, "D04/po", "D04/grn-1", "D04/invoice")
    assert listed(manager)[good] == "NEEDS_REVIEW"
    confirmed(app, manager, good)
    everything = listed(manager)
    assert (everything[good], everything[bad], len(everything)) == ("MATCHED", "MISMATCH", 6)
    assert list(everything.values()).count(None) == 4  # orders and receipts have none
    assert listed(manager, outcome="MATCHED") == {good: "MATCHED"}
    assert listed(manager, outcome="NEEDS_REVIEW") == {}  # not an older result
    assert listed(manager, outcome="MISMATCH", q="UB-7724") == {bad: "MISMATCH"}
    assert listed(stranger, outcome="MATCHED") == {}
    assert manager.get(URL, params={"outcome": "approved"}).status_code == 422
    assert json.dumps(everything).find("approved") == -1
