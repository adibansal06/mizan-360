"""The same invoice sent twice (docs/RECONCILIATION_POLICY.md, section 3)."""

import contextlib
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from mizan import worker
from mizan.ai import Ai
from mizan.models import Invoice, ReconciliationRun
from mizan.reconciliation import runs
from mizan.reconciliation.engine import OtherInvoice, Result, RuleConfig
from mizan.reconciliation.invoice_numbers import is_similar, normalised
from tests.gold import perfect_answer
from tests.reading import add_read, check_all
from tests.test_corrections import change, saved
from tests.test_decisions import manager, org, read, result  # noqa: F401 - fixtures
from tests.test_engine import POLICY, found, printed, run, uid
from tests.test_isolation import add_org
from tests.test_runs import add_policy, all_rows, latest
from tests.test_sums import ONE
from tests.test_vendors import codes, confirmed, link, outcome

# ruff: noqa: F811 - fixtures of other modules

# ---- Numbers ----


@pytest.mark.parametrize(
    ("a", "b", "is_same"),
    [
        ("inv 0045", "INV-0045", True),
        ("INV-0045", "INV-45", False),
        ("1-11", "11-1", True),  # a known limit: a person looks at it
        ("UB-7790", "UB 7790", True),
    ],
)
def test_the_same_number(a: str, b: str, is_same: bool) -> None:
    assert (normalised(a) == normalised(b)) is is_same


@pytest.mark.parametrize(
    ("a", "b", "similar"),
    [
        ("INV-0045", "INV-45", True),  # leading zeros
        ("INV/2026/007", "INV/2026/7", True),
        ("inv 0045", "INV-0045", True),  # the same
        ("1001", "1002", True),  # one character changed
        ("INV-1001", "INV-10011", True),  # added
        ("INV-1001", "INV-101", True),  # removed
        ("INV-1021", "INV-1201", True),  # two neighbours swapped
        ("INV-1001", "INV-1012", False),
        ("INV-1234", "INV-4231", False),  # swapped, but not neighbours
        ("KF/2627/0588", "KF/2627/0631", False),
        ("-", "/", False),  # nothing to compare
        ("0", "00", True),
    ],
)
def test_a_similar_number(a: str, b: str, similar: bool) -> None:
    assert is_similar(a, b) is is_similar(b, a) is similar


# ---- The rules. The invoice is INV-1 of 1 October 2026, over 11,800.00, on PO-1 ----


def other(number: str = "INV-1", **changes: Any) -> OtherInvoice:
    values = {
        "invoice_id": uid("other"), "document_id": uid("other document"), "number": number,
        "document_date": "2026-10-01", "grand_total": "11800.00", "currency": "INR",
        "po_reference": "PO-2", "is_rejected": False, **changes,
    }  # fmt: skip
    return OtherInvoice(**values)


def against(*others: OtherInvoice, config: RuleConfig | None = None, **changes: Any) -> Result:
    given = {"copies": list(others), "document_date": "2026-10-01", **changes}
    return run(config, **given) if config else run(**given)


HARD = [("HOLD", "DUPLICATE_HARD", None)]
SAME_BUT_UNSURE = [("NEEDS_REVIEW", "DUPLICATE_HARD", None)]
SOFT = [("NEEDS_REVIEW", "DUPLICATE_SOFT", None)]


def test_rel_05_the_same_number_in_one_financial_year() -> None:
    result = against(other("inv 1", document_date="2026-04-01", grand_total="5"))
    assert found(result) == HARD  # the amount and the order don't matter
    [reason] = result.reasons
    assert reason.code == "duplicate"
    assert reason.values == {
        "document_id": str(uid("other document")), "number": "inv 1", "date": "2026-04-01",
        "amount": "5",
    }  # fmt: skip
    assert "inv 1 of 1 Apr 2026 over ₹5.00" in reason.sentence


def test_rel_12_the_same_number_in_another_year_and_far_apart() -> None:
    assert found(against(other(document_date="2026-03-20"))) == []


def test_rel_18_the_same_number_on_31_march_and_1_april() -> None:
    result = against(other(document_date="2026-03-31"), document_date="2026-04-01")
    assert found(result) == SOFT
    assert result.reasons[0].code == "possible_duplicate"


def test_rel_17_a_similar_number_and_different_orders() -> None:
    assert found(against(other("INV-2"))) == SOFT


def test_inv_0045_and_inv_45_are_similar_but_not_the_same() -> None:
    assert found(against(other("INV-45"), number="INV-0045")) == SOFT


def test_rel_06_another_number_on_the_same_order() -> None:
    assert found(against(other("ZZ-900", po_reference="PO-1"))) == SOFT


def test_rel_15_another_number_and_another_order() -> None:
    assert found(against(other("ZZ-900"))) == []


@pytest.mark.parametrize(
    ("changes", "is_close"),
    [
        ({"document_date": "2026-09-24"}, True),
        ({"document_date": "2026-09-23"}, False),
        ({"document_date": "2026-10-08"}, True),
        ({"document_date": "2026-10-09"}, False),
        ({"grand_total": "11683.17"}, True),  # 11,683.17 + 1% = 11,800.0017
        ({"grand_total": "11683.16"}, False),
        ({"currency": "USD"}, False),
    ],
)
def test_close_in_date_and_amount(changes: dict[str, Any], is_close: bool) -> None:
    assert found(against(other("INV-2", **changes))) == (SOFT if is_close else [])


def test_the_window_comes_from_the_policy() -> None:
    wide = RuleConfig.model_validate({**POLICY, "dup_days": "30", "dup_amount_pct": "10"})
    far = other("INV-2", document_date="2026-09-05", grand_total="11000")
    assert found(against(far)) == []
    assert found(against(far, config=wide)) == SOFT


def test_until_the_vendor_is_confirmed_nothing_is_on_hold() -> None:
    result = against(other(), vendor_confirmed=False)
    assert ("NEEDS_REVIEW", "DUPLICATE_HARD", None) in found(result)
    assert {r.code for r in result.reasons} == {"possible_duplicate", "vendor_unconfirmed"}


@pytest.mark.parametrize("name", ["number", "document_date"])
def test_an_uncertain_value_on_the_other_invoice_is_no_hold(name: str) -> None:
    assert found(against(other(unsure=[name]))) == SAME_BUT_UNSURE


@pytest.mark.parametrize("name", ["document_date", "grand_total"])
def test_a_missing_value_on_the_other_invoice_rules_nothing_out(name: str) -> None:
    result = against(other("INV-2", **{name: None}))
    assert found(result) == SOFT
    assert name.replace("_", " ").replace("document ", "") in result.reasons[0].sentence


def test_an_uncertain_value_on_this_invoice_is_named_by_the_trust_gate() -> None:
    result = against(unchecked=["document_date"], document_date=None)
    [reason] = result.reasons
    assert reason.rule == "TRUST_GATE"
    assert reason.sentence.endswith("the same invoice sent twice, possible duplicates.")
    assert {"DUPLICATE_HARD", "DUPLICATE_SOFT"} <= set(result.not_checked)
    also = against(other(), unchecked=["document_date"], document_date=None)
    assert ("NEEDS_REVIEW", "DUPLICATE_HARD", None) in found(also)


def test_every_copy_is_named_and_a_rejected_one_says_so() -> None:
    result = against(other(), other("INV-2", is_rejected=True))
    assert found(result) == HARD + SOFT
    assert "rejected" in result.reasons[1].sentence


def test_rel_16_the_quantity_is_still_recorded() -> None:
    from tests.test_engine import order, ordered, receipt

    result = against(
        other(), order=order(ordered("A", 100, "100.00")), receipts=[receipt("G", ("A", 90))],
        printed=printed(ONE),
    )  # fmt: skip
    assert found(result) == [*HARD, ("MISMATCH", "QTY_VS_RECEIVED", 1)]


# ---- Through the database. D18: one order, and the invoice twice (UB-7790 and UB 7790) ----

FIRST, COPY = "D18/invoice-1", "D18/invoice-2"
users = pytest.mark.usefixtures("users")


@pytest.fixture
def order_of(app: FastAPI, org: UUID) -> str:
    return read(app, org, "D18/po", "D18/grn-1")


def dup(client: TestClient, invoice: str) -> list[tuple[str, str]]:
    reasons = result(client, invoice)["run"]["reasons"]
    return [(r["outcome"], r["code"]) for r in reasons if (r["rule"] or "").startswith("DUPL")]


@users
def test_the_second_one_is_stopped_and_names_the_first(
    app: FastAPI, org: UUID, manager: TestClient, order_of: str
) -> None:
    confirmed(app, manager, order_of)
    first, copy = read(app, org, FIRST), read(app, org, COPY)
    assert (dup(manager, first), dup(manager, copy)) == ([], [("HOLD", "duplicate")])
    [reason] = [r for r in result(manager, copy)["run"]["reasons"] if r["code"] == "duplicate"]
    assert reason["other_invoice"] == {
        "document_id": first, "number": "UB-7790", "date": "2026-10-14", "amount": "12649.60",
    }  # fmt: skip


@users
def test_a_copy_whose_vendor_is_only_suggested_and_then_linked(
    app: FastAPI, org: UUID, manager: TestClient, order_of: str
) -> None:
    vendor = confirmed(app, manager, order_of)
    first = read(app, org, FIRST)
    answer = perfect_answer(COPY)
    answer["vendor_gstin"] = {"raw_text": "", "page": 0, "evidence": "",
                              "null_reason": "illegible"}  # fmt: skip
    copy = str(add_read(app.state.engine, COPY, org, answer))
    check_all(app.state.engine)
    assert dup(manager, copy) == [("NEEDS_REVIEW", "possible_duplicate")]
    assert "vendor_unconfirmed" in codes(manager, copy)
    assert link(manager, copy, vendor).status_code == 200
    check_all(app.state.engine)
    assert dup(manager, copy) == [("HOLD", "duplicate")]
    assert dup(manager, first) == []


@users
def test_a_new_vendor_before_and_after_it_is_confirmed(
    app: FastAPI, org: UUID, manager: TestClient, order_of: str
) -> None:
    read(app, org, FIRST)
    copy = read(app, org, COPY)
    assert dup(manager, copy) == [("NEEDS_REVIEW", "possible_duplicate")]
    confirmed(app, manager, copy)
    assert dup(manager, copy) == [("HOLD", "duplicate")]


@users
def test_another_clients_invoice_is_never_found(
    app: FastAPI, org: UUID, manager: TestClient, owner_engine: Engine, order_of: str
) -> None:
    stranger = add_org(owner_engine, "Other")
    add_policy(app.state.engine, stranger)
    for name in ("D18/po", "D18/grn-1", FIRST):
        add_read(app.state.engine, name, stranger)
    check_all(app.state.engine)
    confirmed(app, manager, order_of)
    copy = read(app, org, COPY)
    assert dup(manager, copy) == []
    assert all(
        r.snapshot["copies"] == [] for r in all_rows(app.state.engine, ReconciliationRun, org)
    )


@users
def test_a_corrected_number_checks_the_other_invoice_again_on_another_order(
    app: FastAPI, org: UUID, manager: TestClient, order_of: str
) -> None:
    """The later one names another order, so only the duplicate rule connects the two."""
    confirmed(app, manager, order_of)
    first = read(app, org, FIRST)
    copy = read(app, org, COPY)
    saved(app, manager, copy, change("po_reference", "NIS-PO-9999"))
    assert dup(manager, copy) == [("HOLD", "duplicate")]
    saved(app, manager, first, change("document_number", "ZZ-1"))
    assert dup(manager, copy) == []
    saved(app, manager, first, change("document_number", "UB-7709"))  # two neighbours swapped
    assert dup(manager, copy) == [("NEEDS_REVIEW", "possible_duplicate")]
    saved(app, manager, first, change("grand_total", "10.00"))
    assert dup(manager, copy) == []
    saved(app, manager, first, change("grand_total", "12649.60"))
    saved(app, manager, first, change("document_date", "2026-09-01"))
    assert dup(manager, copy) == []
    saved(app, manager, first, change("vendor_gstin", "06ZQECC0000E1Z2"),
          change("document_number", "UB-7790"))  # fmt: skip
    assert dup(manager, copy) == []  # the same number, but of another vendor (REL-07)


@users
@pytest.mark.parametrize("same_order", [True, False])
def test_two_copies_checked_at_the_same_moment(
    app: FastAPI, org: UUID, manager: TestClient, order_of: str, same_order: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    """At least one must be stopped, also if nothing else connects them."""
    confirmed(app, manager, order_of)
    engine = app.state.engine
    answer = perfect_answer(COPY)
    if not same_order:
        answer["po_reference"] = {"raw_text": "", "page": 0, "evidence": "",
                                  "null_reason": "not_present"}  # fmt: skip
    documents = [add_read(engine, FIRST, org), add_read(engine, COPY, org, answer)]
    real, together = runs.load, threading.Barrier(2)

    def slow(db: Session, invoice: Invoice) -> Any:
        """The worst order: both look at once, and the copy saves long after the original."""
        with contextlib.suppress(threading.BrokenBarrierError):  # something keeps them apart
            together.wait(timeout=1)
        snapshot = real(db, invoice)
        if invoice.document_id == documents[1]:
            threading.Event().wait(1)
        return snapshot

    monkeypatch.setattr(runs, "load", slow)
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda _: worker.run_once(engine, worker.job_types(Ai())), range(2)))
    monkeypatch.undo()
    check_all(engine)
    first, copy = (latest(engine, each, org) for each in documents)
    assert [first.outcome, copy.outcome].count("HOLD") >= 1
    assert dup(manager, str(documents[1])) == [("HOLD", "duplicate")]


@users
def test_a_copy_that_is_read_first_is_stopped_when_the_original_is_read(
    app: FastAPI, org: UUID, manager: TestClient, order_of: str, owner_engine: Engine
) -> None:
    from sqlalchemy import text

    confirmed(app, manager, order_of)
    copy = read(app, org, COPY)
    assert (dup(manager, copy), outcome(manager, copy)) == ([], outcome(manager, copy))
    first = str(add_read(app.state.engine, FIRST, org))
    with owner_engine.begin() as conn:  # uploaded first, but it took longer to read
        conn.execute(
            text("UPDATE documents SET created_at = created_at - interval '1 day' WHERE id = :id"),
            {"id": first},
        )
    check_all(app.state.engine)
    assert (dup(manager, first), dup(manager, copy)) == ([], [("HOLD", "duplicate")])
