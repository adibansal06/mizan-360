"""The matching limits: who may change them, what is allowed, and what is checked again."""

from concurrent.futures import ThreadPoolExecutor
from typing import Any
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from mizan.policy import Role
from tests.conftest import as_app, csrf, log_in
from tests.reading import check_all
from tests.test_decisions import (  # noqa: F401 - fixtures
    decide,
    invoice,
    manager,
    org,
    read,
    result,
)
from tests.test_documents import clerk, error_code, stranger  # noqa: F401 - fixtures
from tests.test_runs import add_policy

pytestmark = pytest.mark.usefixtures("users")

LIMITS = "/api/v1/limits"
STANDARD = {
    "price_pct": "1", "price_abs": "50.00", "line_abs": "1.00", "total_abs": "1.00",
    "qty_tol": "0", "dup_amount_pct": "1", "dup_days": "7",
}  # fmt: skip


def save(
    client: TestClient, version: int = 1, reason: str = "Agreed with audit", **new: Any
) -> Any:
    confirmed = new.pop("quantity_confirmed", False)
    body = {
        "version": version, "reason": reason, "quantity_confirmed": confirmed,
        "limits": {**STANDARD, **new},
    }  # fmt: skip
    return client.post(LIMITS, json=body, headers=csrf(client))


def waiting(engine: Engine) -> int:
    with engine.connect() as conn:
        return int(
            conn.scalars(
                text("SELECT count(*) FROM jobs WHERE type = 'reconcile' AND status = 'queued'")
            ).one()
        )


def test_the_standard_limits_have_no_author(
    org: UUID,  # noqa: F811
    clerk: TestClient,  # noqa: F811
) -> None:
    shown = clerk.get(LIMITS).json()
    assert shown.pop("since") is not None
    assert shown == {
        "version": 1, "limits": STANDARD, "changed_by": None, "reason": None, "open_invoices": 0,
    }  # fmt: skip


def test_open_invoices_are_checked_again_and_decided_ones_keep_their_result(
    app: FastAPI,
    org: UUID,  # noqa: F811
    invoice: str,  # noqa: F811
    manager: TestClient,  # noqa: F811
    owner_engine: Engine,
) -> None:
    others = [read(app, org, "D01/po", "D01/grn-1", "D01/invoice")]
    assert decide(manager, others[0], reason="Not ours").status_code == 201
    before = result(manager, others[0])["run"]
    assert manager.get(LIMITS).json()["open_invoices"] == 1

    done = save(manager, qty_tol="20", quantity_confirmed=True)
    assert done.status_code == 201, done.text
    assert (done.json()["version"], done.json()["checked_again"]) == (2, 1)
    assert waiting(owner_engine) == 1
    stuck = decide(manager, invoice)
    assert (stuck.status_code, error_code(stuck)) == (409, "check_waiting")

    check_all(app.state.engine)
    after = result(manager, invoice)["run"]
    assert (after["policy_version"], after["run_no"]) == (2, 2)
    assert after["limits"]["qty_tol"] == "20"
    assert "MISMATCH" not in [each["outcome"] for each in after["reasons"]]  # 20 too many: allowed
    assert decide(manager, invoice, decision="hold").status_code == 201
    assert result(manager, others[0])["run"] == before


def test_each_order_is_queued_once(
    app: FastAPI,
    org: UUID,  # noqa: F811
    manager: TestClient,  # noqa: F811
    owner_engine: Engine,
) -> None:
    read(app, org, "D18/po", "D18/grn-1", "D18/invoice-1", "D18/invoice-2")
    assert manager.get(LIMITS).json()["open_invoices"] == 2
    assert save(manager, price_pct="2").json()["checked_again"] == 2
    assert waiting(owner_engine) == 1


def test_who_changed_what_and_why(
    org: UUID,  # noqa: F811
    manager: TestClient,  # noqa: F811
    clerk: TestClient,  # noqa: F811
    owner_engine: Engine,
) -> None:
    assert save(manager, price_abs="75", dup_days="14").status_code == 201
    shown = clerk.get(LIMITS).json()
    assert shown["limits"] == {**STANDARD, "price_abs": "75.00", "dup_days": "14"}
    assert (shown["version"], shown["changed_by"], shown["reason"]) == (
        2, "Manager", "Agreed with audit",
    )  # fmt: skip
    with owner_engine.connect() as conn:
        old = conn.execute(text("SELECT params FROM rule_configs WHERE version = 1")).scalar_one()
        diff = conn.execute(
            text("SELECT diff_from_previous FROM rule_configs WHERE version = 2")
        ).scalar_one()
        [(before, after)] = conn.execute(
            text("SELECT before, after FROM audit_events WHERE action = 'limits.changed'")
        ).all()
    assert old == STANDARD
    assert diff == {
        "price_abs": {"from": "50.00", "to": "75.00"}, "dup_days": {"from": "7", "to": "14"},
    }  # fmt: skip
    assert before == {"version": 1, "limits": STANDARD}
    assert after == {"version": 2, "limits": shown["limits"], "checked_again": 0}


@pytest.mark.parametrize(
    ("new", "field", "problem"),
    [
        ({"price_pct": "10.01"}, "price_pct", "too_high"),
        ({"price_pct": "1.234"}, "price_pct", "too_many_decimals"),
        ({"price_pct": "-1"}, "price_pct", "not_a_number"),
        ({"price_abs": "1.005"}, "price_abs", "too_many_decimals"),
        ({"price_abs": ""}, "price_abs", "not_a_number"),
        ({"price_abs": "1e3"}, "price_abs", "not_a_number"),
        ({"price_abs": "५"}, "price_abs", "not_a_number"),
        ({"price_abs": "NaN"}, "price_abs", "not_a_number"),
        ({"line_abs": "10.01"}, "line_abs", "too_high"),
        ({"total_abs": "11"}, "total_abs", "too_high"),
        ({"dup_amount_pct": "11"}, "dup_amount_pct", "too_high"),
        ({"dup_days": "366"}, "dup_days", "too_high"),
        ({"dup_days": "1.5"}, "dup_days", "too_many_decimals"),
        ({"qty_tol": "1"}, "quantity_confirmed", "required"),
        ({"price_pct": "2", "reason": "  "}, "reason", "required"),
        ({"price_pct": "1.00"}, "limits", "nothing_changed"),
    ],
)
def test_what_is_not_allowed(
    org: UUID,  # noqa: F811
    manager: TestClient,  # noqa: F811
    new: dict[str, Any],
    field: str,
    problem: str,
) -> None:
    refused = save(manager, **new)
    assert (refused.status_code, error_code(refused)) == (422, "invalid_limits")
    assert refused.json()["error"]["details"] == [{"field": field, "problem": problem}]
    assert manager.get(LIMITS).json()["version"] == 1


@pytest.mark.parametrize("value", [5, 0.5, None, True])
def test_a_limit_is_text_never_a_json_number(
    org: UUID,  # noqa: F811
    manager: TestClient,  # noqa: F811
    value: object,
) -> None:
    assert save(manager, price_abs=value).status_code == 422


def test_the_highest_values_are_allowed(
    org: UUID,  # noqa: F811
    manager: TestClient,  # noqa: F811
) -> None:
    most: dict[str, Any] = {"price_pct": "10", "line_abs": "10", "total_abs": "10.00",
            "dup_amount_pct": "10", "dup_days": "365", "price_abs": "0"}  # fmt: skip
    assert save(manager, **most).status_code == 201


def test_two_people_at_once_the_second_is_told(
    app: FastAPI,
    org: UUID,  # noqa: F811
    manager: TestClient,  # noqa: F811
) -> None:
    admin = TestClient(app)
    log_in(admin, "admin")
    with ThreadPoolExecutor() as pool:
        first, second = pool.map(
            lambda pair: save(pair[0], price_pct=pair[1]), [(manager, "2"), (admin, "3")]
        )
    assert sorted([first.status_code, second.status_code]) == [201, 409]
    late = second if second.status_code == 409 else first
    assert error_code(late) == "limits_changed"
    shown = manager.get(LIMITS).json()
    assert (shown["version"], shown["limits"]["price_pct"]) == (
        2, "2" if first.status_code == 201 else "3",
    )  # fmt: skip


def test_another_client_is_untouched(
    app: FastAPI,
    org: UUID,  # noqa: F811
    invoice: str,  # noqa: F811
    manager: TestClient,  # noqa: F811
    stranger: TestClient,  # noqa: F811
    owner_engine: Engine,
) -> None:
    with owner_engine.connect() as conn:
        theirs = conn.scalars(text("SELECT id FROM orgs WHERE id <> :org"), {"org": org}).one()
    add_policy(app.state.engine, theirs)
    assert stranger.get(LIMITS).json()["open_invoices"] == 0
    assert save(manager, price_pct="3").status_code == 201
    shown = stranger.get(LIMITS).json()
    assert (shown["version"], shown["limits"]) == (1, STANDARD)


def test_a_clerk_reads_and_a_program_does_neither(
    org: UUID,  # noqa: F811
    clerk: TestClient,  # noqa: F811
    client: TestClient,
    use_key: Any,
    users: dict[Role, UUID],
) -> None:
    assert clerk.get(LIMITS).status_code == 200
    assert error_code(save(clerk, price_pct="2")) == "forbidden"
    use_key(org)
    assert error_code(client.get(LIMITS, headers=as_app())) == "human_required"
