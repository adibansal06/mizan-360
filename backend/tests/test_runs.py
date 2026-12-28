"""From saved readings to stored results: the snapshot, the runs, the cases and the triggers.

The dev sets use made-up perfect answers from their gold files, so this tests the matching and
says nothing about how well an AI reads.
"""

import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from itertools import permutations
from typing import Any
from uuid import UUID, uuid4

import pytest
from eval.extraction import cases_of
from sqlalchemy import Engine, func, select, text
from sqlalchemy.exc import IntegrityError, ProgrammingError
from sqlalchemy.orm import Session

from mizan import jobs, worker
from mizan.ai import Ai
from mizan.db import scope_to_org
from mizan.models import (
    Approval,
    Case,
    Discrepancy,
    Document,
    Invoice,
    Job,
    LineResultRow,
    ReconciliationRun,
    RuleConfigVersion,
)
from mizan.policy_config import DEFAULT_POLICY, active_policy, add_default_policy
from mizan.reconciliation import runs
from mizan.reconciliation.engine import NOT_BUILT, VERSION, ReconInput, RuleConfig, reconcile
from tests.ai import make_ai, perfect
from tests.conftest import TEST_ORG
from tests.gold import pdf_bytes, perfect_answer
from tests.reading import add_read, check_all
from tests.test_isolation import add_org, add_user
from tests.test_jobs import get_errors

# In the dataset these are flags beside the reason, not its code.
FLAGS = {"wrong_tax_head", "tax_rate_mismatch"}


def add_policy(engine: Engine, org: UUID, **changes: str) -> None:
    """The client's default version, or its next version with these changes."""
    with Session(engine) as db, db.begin():
        scope_to_org(db, org)
        add_default_policy(db)
        if changes:
            last = active_policy(db)
            user = db.scalars(text("SELECT id FROM users WHERE org_id = :o"), {"o": org}).first()
            db.add(
                RuleConfigVersion(
                    version=last.version + 1, params={**last.params, **changes},
                    is_system_default=False, created_by=user, reason="test",
                )
            )  # fmt: skip


@pytest.fixture
def org(queue: Engine, owner_engine: Engine) -> UUID:
    add_user(owner_engine, TEST_ORG, "manager")
    add_policy(queue, TEST_ORG)
    return TEST_ORG


@pytest.fixture
def vendor_confirmed(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every vendor counts as confirmed. The real way is in test_vendors.py."""
    _change_snapshots(monkeypatch, vendor_confirmed=True)


@pytest.fixture
def can_match(monkeypatch: pytest.MonkeyPatch) -> None:
    """Also as if every check existed."""
    _change_snapshots(monkeypatch, vendor_confirmed=True, not_built=[])


def _change_snapshots(monkeypatch: pytest.MonkeyPatch, **changes: Any) -> None:
    real = runs.load
    monkeypatch.setattr(
        runs, "load", lambda db, invoice: real(db, invoice).model_copy(update=changes)
    )


def all_rows(engine: Engine, table: Any, org: UUID = TEST_ORG) -> list[Any]:
    with Session(engine, expire_on_commit=False) as db:
        scope_to_org(db, org)
        return list(db.scalars(select(table)))


def latest(engine: Engine, document: UUID, org: UUID = TEST_ORG) -> ReconciliationRun:
    with Session(engine, expire_on_commit=False) as db:
        scope_to_org(db, org)
        invoice = db.scalars(select(Invoice).where(Invoice.document_id == document)).one()
        run = runs.current(db, invoice.id)
        assert run is not None
        return run


def result(engine: Engine, document: UUID, org: UUID = TEST_ORG) -> dict[str, Any]:
    """The current result in the shape of the manifest."""
    run = latest(engine, document, org)
    with Session(engine) as db:
        scope_to_org(db, org)
        names = {i: n for i, n in db.execute(select(Document.id, Document.document_number))}
        reasons = runs.reasons_of(db, run.id)
        lines = runs.lines_of(db, run.id)
        return {
            "outcome": run.outcome,
            "reasons": [
                (r.outcome, r.rule_id, None if r.code in FLAGS else r.code, r.line, r.difference)
                for r in reasons
            ],
            "lines": [
                (x.line, x.po_line, x.mode, x.outcome,
                 sorted(str(names[UUID(s["document_id"])]) for s in x.receipts))
                for x in lines
            ],
        }  # fmt: skip


def expected(case: str, gold: dict[str, Any]) -> dict[str, Any]:
    def number(name: str) -> str:
        found: str = perfect_answer(f"{case}/{name.removesuffix('.pdf')}")["document_number"][
            "raw_text"
        ]
        return found

    reasons = [r for r in gold["reasons"] if r["rule"] not in NOT_BUILT]
    return {
        "reasons": [
            (r["outcome"], r["rule"], r["code"], r["line"],
             None if r["difference"] is None else Decimal(r["difference"]))
            for r in reasons
        ],
        "lines": [
            (x["line"], None if x["po_line"] is None else str(x["po_line"]), x["mode"],
             x["outcome"], sorted(number(name) for name in x["grns"]))
            for x in gold["lines"]
        ],
        "outcome": gold["outcome"] if len(reasons) == len(gold["reasons"]) else "MATCHED",
    }  # fmt: skip


# ---- The dev sets ----

STEPS = [
    pytest.param(case["id"], step, id=f"{case['id']}-{step['step']}")
    for case in cases_of("dev")
    for step in case["steps"]
    if step["marked_as"] == "not_marked"  # marking as goods or service comes on Day 5
]


@pytest.mark.usefixtures("org", "can_match")
@pytest.mark.parametrize(("case", "step"), STEPS)
def test_dev_sets_give_the_expected_outcome_lines_and_reasons(
    queue: Engine, case: str, step: dict[str, Any]
) -> None:
    """All dev sets. Where the only expected reason is a duplicate, nothing is found yet (D18)."""
    documents = {
        name: add_read(queue, f"{case}/{name.removesuffix('.pdf')}", TEST_ORG)
        for name in step["documents"]
    }
    check_all(queue)
    found = result(queue, documents[step["invoice"]])
    # po_line in the dataset is the order's position; every dev order prints 1, 2, 3...
    assert found == expected(case, step["gold"])


@pytest.mark.usefixtures("org")
def test_without_a_confirmed_vendor_no_invoice_can_match(queue: Engine) -> None:
    documents = [add_read(queue, f"D01/{n}", TEST_ORG) for n in ("po", "grn-1", "invoice")]
    check_all(queue)
    found = result(queue, documents[-1])
    assert found["outcome"] == "NEEDS_REVIEW"
    assert [r[2] for r in found["reasons"]] == ["checks_not_built", "vendor_unconfirmed"]
    assert len(all_rows(queue, Case)) == 1


# ---- What a run stores ----


@pytest.mark.usefixtures("org", "can_match")
def test_a_run_stores_everything_it_used(queue: Engine) -> None:
    for name in ("po", "grn-1"):
        add_read(queue, f"D04/{name}", TEST_ORG)
    run = latest_after(queue, add_read(queue, "D04/invoice", TEST_ORG))
    [policy] = all_rows(queue, RuleConfigVersion)
    assert run.rule_config_id == policy.id
    assert run.limits == policy.params == DEFAULT_POLICY
    assert run.not_checked == []  # `can_match` says that every check exists
    assert len(run.snapshot_hash) == 64
    [reason] = all_rows(queue, Discrepancy)
    assert (reason.rule_id, reason.rule_version, reason.difference) == (
        "QTY_VS_RECEIVED",
        VERSION,
        20,
    )
    assert reason.limits == {"qty_tol": "0"}
    assert "120 invoiced, but only 100 accepted" in reason.sentence
    first = next(row for row in all_rows(queue, LineResultRow) if row.line == 1)
    assert [first.ordered, first.accepted, first.invoiced] == [120, 100, 120]
    assert [first.order_price, first.invoice_price] == [Decimal("245.00")] * 2
    assert first.po_line_id and first.invoice_line_id


def latest_after(engine: Engine, document: UUID) -> ReconciliationRun:
    check_all(engine)
    return latest(engine, document)


@pytest.mark.usefixtures("org", "can_match")
def test_replaying_a_stored_snapshot_gives_the_stored_result(queue: Engine) -> None:
    documents = [add_read(queue, f"D04/{n}", TEST_ORG) for n in ("po", "grn-1", "invoice")]
    check_all(queue)
    run = latest(queue, documents[-1])
    again = reconcile(
        ReconInput.model_validate(run.snapshot), RuleConfig.model_validate(run.limits)
    )
    stored = result(queue, documents[-1])
    assert again.outcome == stored["outcome"] == "MISMATCH"
    assert [(r.outcome, r.rule, r.code, r.line, r.difference) for r in again.reasons] == stored[
        "reasons"
    ]
    with Session(queue) as db:
        scope_to_org(db, TEST_ORG)
        assert [r.sentence for r in runs.reasons_of(db, run.id)] == [
            r.sentence for r in again.reasons
        ]
    assert runs.hash_of(run.snapshot) == run.snapshot_hash


@pytest.mark.usefixtures("org", "can_match")
def test_the_same_documents_under_two_policy_versions(queue: Engine) -> None:
    """D08: the price is 425.00 (5%) above the order."""
    add_read(queue, "D08/po", TEST_ORG)
    first = add_read(queue, "D08/invoice", TEST_ORG)
    check_all(queue)
    old = latest(queue, first)
    add_policy(queue, TEST_ORG, price_pct="5", price_abs="425.00")
    check_again(queue, first)
    new = latest(queue, first)
    assert (old.outcome, new.outcome) == ("MISMATCH", "MATCHED_WITHIN_TOLERANCE")
    assert old.rule_config_id != new.rule_config_id
    assert old.snapshot_hash == new.snapshot_hash
    assert (old.limits["price_abs"], new.limits["price_abs"]) == ("50.00", "425.00")
    [kept, _] = sorted(all_rows(queue, ReconciliationRun), key=lambda run: run.run_no)
    assert (kept.id, kept.outcome) == (old.id, "MISMATCH")


def check_again(engine: Engine, document: UUID) -> None:
    with Session(engine) as db, db.begin():
        scope_to_org(db, TEST_ORG)
        payload = {"document_id": str(document)}
        jobs.enqueue(db, "reconcile", payload, org_id=TEST_ORG, key=f"test:{uuid4()}")
    check_all(engine)


@pytest.mark.usefixtures("org", "can_match")
def test_two_clients_can_have_different_limits(queue: Engine, owner_engine: Engine) -> None:
    other = add_org(owner_engine, "Other")
    add_user(owner_engine, other, "other")
    add_policy(queue, other, price_pct="5", price_abs="425.00")
    outcomes = {}
    for client in (TEST_ORG, other):
        add_read(queue, "D08/po", client)
        document = add_read(queue, "D08/invoice", client)
        check_all(queue)
        outcomes[client] = latest(queue, document, client).outcome
    assert outcomes == {TEST_ORG: "MISMATCH", other: "MATCHED_WITHIN_TOLERANCE"}


@pytest.mark.usefixtures("can_match")
def test_a_client_without_a_policy_gets_an_error_not_a_guess(queue: Engine) -> None:
    add_read(queue, "D08/invoice", TEST_ORG)
    check_all(queue)
    assert all_rows(queue, ReconciliationRun) == []
    assert [error.error_type for error in get_errors(queue)] == ["NoPolicy"]


# ---- When to check, and in which order files arrive ----


@pytest.mark.usefixtures("org", "can_match")
@pytest.mark.parametrize("check_between", [True, False])
def test_every_upload_order_ends_the_same(
    queue: Engine, owner_engine: Engine, check_between: bool
) -> None:
    """D13: two invoices on one order. Together they bill 10 too many, on the later one."""
    ends = set()
    for n, files in enumerate(permutations(("po", "grn-1", "invoice-1", "invoice-2"))):
        client = add_org(owner_engine, f"Client {n}")
        add_policy(queue, client)
        documents = {}
        for name in files:
            documents[name] = add_read(queue, f"D13/{name}", client)
            if check_between:
                check_all(queue)
        check_all(queue)
        ends.add(str([result(queue, documents[f"invoice-{i}"], client) for i in (1, 2)]))
    assert len(ends) == 1
    [end] = ends
    assert end.index("'MATCHED'") < end.index("'MISMATCH'")


@pytest.mark.usefixtures("org", "can_match")
def test_a_receipt_that_arrives_later_starts_a_new_check_and_keeps_the_old_result(
    queue: Engine,
) -> None:
    add_read(queue, "D06/po", TEST_ORG)
    invoice = add_read(queue, "D06/invoice", TEST_ORG)
    check_all(queue)
    assert latest(queue, invoice).outcome == "INCOMPLETE"
    add_read(queue, "D06/grn-1", TEST_ORG)
    check_all(queue)
    found = sorted(all_rows(queue, ReconciliationRun), key=lambda run: run.run_no)
    assert [(run.run_no, run.outcome) for run in found] == [(1, "INCOMPLETE"), (2, "MATCHED")]
    [case] = all_rows(queue, Case)  # one for each invoice, and only a person closes it
    assert case.status == "open"


@pytest.mark.usefixtures("org", "can_match")
def test_a_matched_invoice_opens_no_case(queue: Engine) -> None:
    for name in ("po", "grn-1", "invoice"):
        add_read(queue, f"D01/{name}", TEST_ORG)
    check_all(queue)
    assert all_rows(queue, Case) == []


@pytest.mark.usefixtures("org")
def test_a_check_that_finds_nothing_new_adds_no_run(queue: Engine) -> None:
    """Otherwise a manager's decision would be refused for no reason."""
    invoice = add_read(queue, "D04/invoice", TEST_ORG)
    check_all(queue)
    check_again(queue, invoice)
    add_read(queue, "D04/grn-1", TEST_ORG)  # its order isn't here yet, so nothing changes
    check_all(queue)
    assert latest(queue, invoice).run_no == 1


@pytest.mark.usefixtures("org")
def test_the_job_says_nothing_about_the_document(queue: Engine) -> None:
    for name in ("po", "invoice"):
        add_read(queue, f"D04/{name}", TEST_ORG)
    with Session(queue) as db:
        found = db.scalars(select(Job)).all()
        assert {job.type for job in found} == {"reconcile"}
        assert len({job.idempotency_key for job in found}) == 2
        for job in found:
            assert set(job.payload) == {"document_id"}
            assert "NIS-PO" not in job.idempotency_key


@pytest.mark.usefixtures("org")
def test_a_document_whose_type_is_in_question_takes_no_part(queue: Engine) -> None:
    add_read(queue, "D04/invoice", TEST_ORG)
    answer = {**perfect_answer("D04/po"), "detected_type": "invoice"}
    add_read(queue, "D04/po", TEST_ORG, answer)
    check_all(queue)
    [run] = all_rows(queue, ReconciliationRun)
    assert run.outcome == "HOLD"


@pytest.mark.usefixtures("org", "can_match")
def test_the_whole_way_through_the_queue(queue: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    from mizan import pdf
    from tests.test_reading import add

    monkeypatch.setattr(pdf, "page_image", lambda data, page_no, kind="png": b"\x89PNG" + bytes(20))
    names = ("D04/po", "D04/grn-1", "D04/invoice")
    documents = [add(queue, name, data=pdf_bytes(name)) for name in names]
    ai, _ = make_ai(*[perfect(name) for name in names])
    while worker.run_once(queue, worker.job_types(ai)):
        pass
    assert latest(queue, documents[-1]).outcome == "MISMATCH"


# ---- Trust ----


@pytest.mark.usefixtures("org", "can_match")
@pytest.mark.parametrize(
    ("file", "where", "name"),
    [
        ("invoice", None, "grand_total"),
        ("invoice", None, "vendor_gstin"),
        ("invoice", 0, "amount"),
        ("po", None, "document_date"),
        ("po", 0, "unit_price"),
        ("grn-1", None, "document_date"),
        ("grn-1", 1, "accepted_qty"),
    ],
)
def test_an_unverified_critical_field_never_matches(
    queue: Engine, file: str, where: int | None, name: str
) -> None:
    documents = {}
    for each in ("po", "grn-1", "invoice"):
        answer = perfect_answer(f"D01/{each}")
        if each == file and where is None:
            answer[name] |= {"evidence": "words that are not on the page"}
        elif each == file and where is not None:
            answer["lines"][where] |= {name: "", "illegible": [name]}
        documents[each] = add_read(queue, f"D01/{each}", TEST_ORG, answer)
    check_all(queue)
    found = result(queue, documents["invoice"])
    assert found["outcome"] == "NEEDS_REVIEW"
    assert {r[1] for r in found["reasons"]} == {"TRUST_GATE"}


@pytest.mark.usefixtures("org", "can_match")
@pytest.mark.parametrize(
    ("name", "code"),
    [("item_code", "line_unpaired"), ("goods_or_service", "goods_or_service_unknown")],
)
def test_a_guessed_item_code_or_goods_or_service_is_not_used(
    queue: Engine, name: str, code: str
) -> None:
    """Not critical fields, but a wrong one could skip the receipt or compare the wrong lines."""
    answer = perfect_answer("D08/po")
    answer["lines"][0] |= {name: "goods" if name == "goods_or_service" else "NOT-PRINTED"}
    add_read(queue, "D08/po", TEST_ORG, answer)
    invoice = add_read(queue, "D08/invoice", TEST_ORG)
    check_all(queue)
    found = result(queue, invoice)
    assert code in {r[2] for r in found["reasons"]}
    assert found["outcome"] != "MATCHED"


# ---- The total with tax read as the amount, in every row (H07) ----


@pytest.mark.usefixtures("org", "can_match")
@pytest.mark.parametrize("with_tax", [False, True])
def test_the_total_with_tax_as_the_amount_is_caught_in_every_row(
    queue: Engine, with_tax: bool
) -> None:
    """The page check can't see it: both numbers stand in every row, and the one with tax is below
    the word "Amount"."""
    answer = perfect_answer("H07/invoice")
    for row, total in zip(answer["lines"], ("4,956.00", "4,248.00"), strict=True):
        row["evidence"] = row["evidence"].replace(row["amount"], total)
        row["amount"] = total if with_tax else row["amount"]
    for name in ("po", "grn-1"):
        add_read(queue, f"H07/{name}", TEST_ORG)
    invoice = add_read(queue, "H07/invoice", TEST_ORG, answer if with_tax else None)
    check_all(queue)
    found = result(queue, invoice)
    if not with_tax:
        assert (found["outcome"], found["reasons"]) == ("MATCHED", [])
        return
    assert found["outcome"] == "MISMATCH"
    assert [r[1:] for r in found["reasons"] if r[1] == "LINE_ARITHMETIC"] == [
        ("LINE_ARITHMETIC", None, 1, Decimal("756")), ("LINE_ARITHMETIC", None, 2, Decimal("648")),
    ]  # fmt: skip


# ---- Two at the same time ----


@pytest.mark.usefixtures("org", "can_match")
def test_checks_of_one_order_wait_for_each_other(
    queue: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("po", "grn-1", "invoice-1", "invoice-2"):
        add_read(queue, f"D13/{name}", TEST_ORG)
    inside, most, guard = 0, 0, threading.Lock()
    real = runs.load

    def slow(*args: Any) -> Any:
        nonlocal inside, most
        with guard:
            inside += 1
            most = max(most, inside)
        threading.Event().wait(0.1)
        snapshot = real(*args)
        with guard:
            inside -= 1
        return snapshot

    monkeypatch.setattr(runs, "load", slow)
    with ThreadPoolExecutor(4) as pool:
        done = [pool.submit(worker.run_once, queue, worker.job_types(Ai())) for _ in range(4)]
        assert all(future.result(timeout=60) for future in done)
    assert most == 1
    with Session(queue) as db:
        assert db.scalars(select(Job.status).distinct()).all() == ["done"]
    assert {run.run_no for run in all_rows(queue, ReconciliationRun)} == {1}


# ---- Isolation, and history that can't be rewritten ----

TABLES = (RuleConfigVersion, ReconciliationRun, LineResultRow, Discrepancy, Case)


@pytest.mark.usefixtures("org")
def test_another_client_sees_nothing_and_cannot_link(queue: Engine, owner_engine: Engine) -> None:
    other = add_org(owner_engine, "Other")
    stranger = add_user(owner_engine, other, "stranger")
    for name in ("po", "invoice"):
        add_read(queue, f"D04/{name}", TEST_ORG)
    check_all(queue)
    for table in TABLES:
        assert all_rows(queue, table), table
        assert all_rows(queue, table, other) == []
    [policy], [run], [case], [invoice] = (
        all_rows(queue, table) for table in (RuleConfigVersion, ReconciliationRun, Case, Invoice)
    )
    line = all_rows(queue, LineResultRow)[0]
    result: dict[str, Any] = {
        "outcome": "HOLD", "snapshot": {}, "snapshot_hash": "x", "engine_version": "1",
        "limits": {}, "not_checked": [], "run_no": 9,
    }  # fmt: skip
    links: list[Callable[[], object]] = [
        lambda: ReconciliationRun(invoice_id=invoice.id, rule_config_id=policy.id, **result),
        lambda: LineResultRow(
            run_id=run.id, line=9, invoice_line_id=line.invoice_line_id, receipts=[]
        ),
        lambda: Discrepancy(
            run_id=run.id, position=9, outcome="HOLD", code="x", rule_version="1", values={},
            limits={}, sentence="x",
        ),
        lambda: Case(invoice_id=invoice.id),
        lambda: Approval(
            case_id=case.id, invoice_id=invoice.id, run_id=run.id, decision="hold", reason="x",
            decided_by=stranger,
        ),
    ]  # fmt: skip
    for make in links:
        with Session(queue) as db:
            scope_to_org(db, other)
            db.add(make())
            with pytest.raises(IntegrityError, match="violates foreign key"):
                db.flush()


@pytest.mark.parametrize(
    "table", ["rule_configs", "reconciliation_runs", "line_results", "discrepancies", "approvals"]
)
@pytest.mark.parametrize("statement", ["UPDATE {} SET id = id", "DELETE FROM {}", "TRUNCATE {}"])
def test_history_can_never_be_changed(queue: Engine, table: str, statement: str) -> None:
    with Session(queue) as db, pytest.raises(ProgrammingError, match="permission denied"):
        db.execute(text(statement.format(table)))


@pytest.mark.usefixtures("org")
def test_only_the_first_version_has_no_person(queue: Engine) -> None:
    def version(**values: Any) -> RuleConfigVersion:
        return RuleConfigVersion(**{"params": DEFAULT_POLICY, "reason": "x", **values})

    for wrong in (
        version(version=2, is_system_default=False),
        version(version=2, is_system_default=True),
        version(version=1, is_system_default=True),
    ):
        with Session(queue) as db:
            scope_to_org(db, TEST_ORG)
            db.add(wrong)
            with pytest.raises(IntegrityError):
                db.flush()


@pytest.mark.usefixtures("org")
def test_adding_the_default_policy_twice_changes_nothing(queue: Engine) -> None:
    add_policy(queue, TEST_ORG)
    [only] = all_rows(queue, RuleConfigVersion)
    assert (only.version, only.is_system_default, only.created_by) == (1, True, None)
    with Session(queue) as db:
        assert db.scalar(select(func.count()).select_from(RuleConfigVersion)) == 0  # no client set
