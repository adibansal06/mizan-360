"""The AI step of the `ingest` job: what is saved, what it costs, and what happens when it fails
(PRODUCT_REQUIREMENTS §3b, G3 to G5 and G7)."""

import json
from collections.abc import Callable
from datetime import timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.exc import IntegrityError, ProgrammingError
from sqlalchemy.orm import Session

from mizan import ingest, jobs, pdf, prices, worker
from mizan.ai import Ai
from mizan.db import scope_to_org
from mizan.llm import TIMEOUT_SECONDS, LLMRequest, LLMResult, Text, worst_cost
from mizan.logging import configure_logging
from mizan.models import (
    Document,
    ExtractedField,
    ExtractedLine,
    ExtractionRun,
    GoodsReceipt,
    GrnLine,
    Invoice,
    InvoiceLine,
    LlmCall,
    PoLine,
    PurchaseOrder,
)
from mizan.storage import blobs
from tests.ai import MODEL, answered, down, make_ai, perfect
from tests.conftest import TEST_ORG
from tests.gold import gold, pdf_bytes, perfect_answer
from tests.pdfs import fitz
from tests.test_document_jobs import job_of, state
from tests.test_isolation import add_org
from tests.test_jobs import get_errors

D04 = "D04/invoice"
TABLES = (ExtractionRun, ExtractedField, ExtractedLine, Invoice, InvoiceLine, PurchaseOrder, PoLine,
          GoodsReceipt, GrnLine)  # fmt: skip


@pytest.fixture(autouse=True)
def pages_are_read_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """Opening a PDF is slow, and tested elsewhere."""
    monkeypatch.setattr(pdf, "page_image", lambda data, page_no, kind="png": b"\x89PNG" + bytes(20))


def add(
    engine: Engine, name: str = D04, doc_type: str = "", org: UUID = TEST_ORG, data: bytes = b""
) -> UUID:
    data = data or pdf_bytes(name)
    with Session(engine) as db, db.begin():
        scope_to_org(db, org)
        document = Document(
            doc_type=doc_type or gold(name)["doc_type"], sha256=str(hash((name, org, data))),
            file_name="x.pdf", byte_size=1, page_count=fitz.open(stream=data).page_count,
        )  # fmt: skip
        db.add(document)
        db.flush()
        blobs.put(db, document.id, data)
        payload = {"document_id": str(document.id)}
        jobs.enqueue(db, "ingest", payload, org_id=org, key=f"ingest:{document.id}")
        return document.id


def work(engine: Engine, ai: Ai, times: int = 1) -> None:
    """Runs the job, and its retries without the wait."""
    for _ in range(times):
        with engine.begin() as conn:
            conn.execute(text("UPDATE jobs SET run_after = now() WHERE status = 'queued'"))
        worker.run_once(engine, worker.job_types(ai))


def rows(engine: Engine, table: Any, org: UUID = TEST_ORG) -> list[Any]:
    with Session(engine, expire_on_commit=False) as db:
        scope_to_org(db, org)
        return list(db.scalars(select(table)))


def nothing_saved(engine: Engine) -> bool:
    return not any(rows(engine, table) for table in TABLES if table is not ExtractionRun)


# ---- What is saved ----


def test_an_invoice(queue: Engine) -> None:
    document = add(queue)
    ai, provider = make_ai(perfect(D04))
    work(queue, ai)
    assert state(queue, document) == ("extracted", None)
    fields = {row.name: row for row in rows(queue, ExtractedField)}
    total = fields["grand_total"]
    assert (total.raw_text, total.value, total.page_no) == ("₹56,817.00", "56817.00", 1)
    assert (total.confidence, total.problem, total.needs_check) == ("verified", None, False)
    assert (fields["discount"].confidence, fields["discount"].problem) == (
        "missing", "not_present",
    )  # fmt: skip
    first, _ = sorted(rows(queue, ExtractedLine), key=lambda row: row.position)
    assert first.cells["amount"] == {
        "raw_text": "29,400.00", "value": "29400.00", "confidence": "verified", "problem": None,
        "needs_check": False,
    }  # fmt: skip
    assert "BR-6205-2RS" in first.evidence

    [invoice] = rows(queue, Invoice)
    assert (invoice.document_id, invoice.document_number) == (document, "UB-7724")
    assert (invoice.po_reference, str(invoice.document_date)) == ("NIS-PO-2318", "2026-08-26")
    assert (invoice.grand_total, invoice.igst) == (Decimal("56817.00"), Decimal("8667.00"))
    line = next(row for row in rows(queue, InvoiceLine) if row.position == 1)
    assert (line.qty, line.unit_price, line.amount) == (120, Decimal("245.00"), 29400)
    assert (line.extracted_line_id, line.line_kind) == (first.id, "item")
    [saved] = rows(queue, Document)
    assert (saved.document_number, saved.vendor_name) == ("UB-7724", "Udaharan Bearings Pvt. Ltd.")
    [request] = provider.requests
    assert request.model == MODEL


def test_an_order_and_a_receipt(queue: Engine) -> None:
    add(queue, "D04/po")
    add(queue, "D04/grn-1")
    ai, _ = make_ai(perfect("D04/po"), perfect("D04/grn-1"))
    work(queue, ai, times=2)
    [order], [receipt] = rows(queue, PurchaseOrder), rows(queue, GoodsReceipt)
    assert (order.document_number, order.grand_total) == ("NIS-PO-2318", Decimal("56817.00"))
    assert receipt.po_reference == "NIS-PO-2318"
    assert {line.receipt_required for line in rows(queue, PoLine)} == {True}
    truth = gold("D04/grn-1")["lines"]
    assert [int(line.accepted_qty) for line in rows(queue, GrnLine)] == [
        int(line["accepted_qty"]["value"]) for line in truth
    ]


def test_another_charge_is_a_line_of_its_own_kind(queue: Engine) -> None:
    add(queue, "D15/invoice")
    work(queue, make_ai(perfect("D15/invoice"))[0])
    assert [(line.description, line.amount) for line in rows(queue, InvoiceLine)
            if line.line_kind == "other_charge"] == [("Collection and delivery", 350)]  # fmt: skip


def test_an_ambiguous_date_needs_a_person(queue: Engine) -> None:
    document = add(queue, "D07/invoice")
    work(queue, make_ai(perfect("D07/invoice"))[0])
    assert state(queue, document) == ("needs_review", None)
    date = next(row for row in rows(queue, ExtractedField) if row.name == "document_date")
    assert (date.raw_text, date.value, date.problem) == ("08/09/2026", None, "ambiguous_date")
    assert rows(queue, Invoice)[0].document_date is None


def test_two_orders_may_share_a_number(queue: Engine) -> None:
    add(queue, "D04/po")
    add(queue, "D04/po", data=pdf_bytes("D04/po") + b"\n")
    work(queue, make_ai(perfect("D04/po"), perfect("D04/po"))[0], times=2)
    assert [row.document_number for row in rows(queue, PurchaseOrder)] == ["NIS-PO-2318"] * 2


def test_the_page_text_and_picture_are_sent_and_document_text_is_only_data(queue: Engine) -> None:
    add(queue)
    ai, provider = make_ai(perfect(D04))
    work(queue, ai)
    [request] = provider.requests
    sent = " ".join(part.text for part in request.content if isinstance(part, Text))
    assert "UB-7724" in sent and "UB-7724" not in request.system
    assert sum(not isinstance(part, Text) for part in request.content) == 1


def test_a_page_without_text_means_review(queue: Engine) -> None:
    document = fitz.open(stream=pdf_bytes(D04))
    document.new_page().draw_rect((50, 50, 300, 300))
    added = add(queue, data=document.tobytes())
    work(queue, make_ai(perfect(D04))[0])
    assert state(queue, added) == ("needs_review", None)


# ---- The document isn't what the uploader said ----


def test_another_type_keeps_the_document_out_of_matching(queue: Engine) -> None:
    document = add(queue, doc_type="invoice")
    answer = {**perfect_answer(D04), "detected_type": "purchase_order"}
    work(queue, make_ai(answered(answer))[0])
    assert state(queue, document) == ("needs_review", None)
    [saved] = rows(queue, Document)
    assert saved.type_mismatch and saved.detected_type == "purchase_order"
    assert rows(queue, ExtractedField) and not rows(queue, Invoice)


# ---- No key ----


@pytest.mark.parametrize("missing", ["provider", "model"])
def test_without_a_key_or_a_model(queue: Engine, missing: str) -> None:
    document = add(queue)
    ai, provider = make_ai(**{missing: None})
    work(queue, ai)
    assert state(queue, document) == ("failed", "ai_not_configured")
    assert rows(queue, LlmCall) == [] and provider.requests == []


def test_a_refused_key(queue: Engine) -> None:
    document = add(queue)
    work(queue, make_ai(down("not_authorised"))[0])
    assert state(queue, document) == ("failed", "ai_not_configured")
    assert job_of(queue, document).attempts == 1


def test_a_daily_limit_fails_at_once_because_waiting_seconds_cannot_help(queue: Engine) -> None:
    document = add(queue)
    ai, provider = make_ai(down("daily_limit"))
    work(queue, ai)
    assert state(queue, document) == ("failed", "ai_unavailable")
    assert len(provider.requests) == 1
    assert get_errors(queue) == []


# ---- G3: the provider is down ----


@pytest.mark.parametrize("kind", ["timeout", "connection", "rate_limited", "server_error"])
def test_g3_the_document_fails_after_the_last_attempt_and_retry_works(
    queue: Engine, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    document = add(queue)
    ai, provider = make_ai(*[down(kind)] * 5, perfect(D04))
    work(queue, ai, times=4)
    assert state(queue, document) == ("processing", None)
    work(queue, ai)
    assert state(queue, document) == ("failed", "ai_unavailable")
    job = job_of(queue, document)
    assert (job.attempts, job.last_error) == (5, "ai_unavailable")
    assert get_errors(queue) == []  # llm_calls has them; it isn't a fault in Mizan
    assert len(provider.requests) == 5
    with Session(queue) as db:
        scope_to_org(db, TEST_ORG)
        assert blobs.get(db, document) == pdf_bytes(D04)
        assert jobs.retry(db, org_id=TEST_ORG, key=f"ingest:{document}")
        db.get_one(Document, document).status = "uploaded"
        db.get_one(Document, document).failure_reason = None
        db.commit()

    def not_again(data: bytes) -> None:
        raise AssertionError("the pages were already saved")

    monkeypatch.setattr(pdf, "read_pages", not_again)
    work(queue, ai)
    assert state(queue, document) == ("extracted", None)


@pytest.mark.parametrize(
    ("fault", "reason"),
    [("llm:timeout", "ai_unavailable"), ("llm:429", "ai_unavailable"),
     ("llm:500", "ai_unavailable"), ("llm:bad_output", "schema")],
)  # fmt: skip
def test_a_planned_fault_shows_the_fallback_without_a_call(
    queue: Engine, fault: str, reason: str
) -> None:
    document = add(queue)
    ai, provider = make_ai(fault=fault)
    work(queue, ai, times=5)
    assert state(queue, document) == ("failed", reason)
    assert provider.requests == []
    assert {call.cost_usd for call in rows(queue, LlmCall)} == {0}


# ---- G4: the budget ----


def test_g4_no_call_is_made_when_the_budget_is_used_up(queue: Engine) -> None:
    for budget in ("daily_budget", "document_budget"):
        document = add(queue, data=pdf_bytes(D04) + budget.encode())
        ai, provider = make_ai(**{budget: Decimal(0)})
        work(queue, ai)
        assert state(queue, document) == ("failed", "budget_exceeded")
        assert job_of(queue, document).attempts == 1
        assert provider.requests == [] and rows(queue, LlmCall) == []


def test_the_budget_is_checked_with_the_most_a_call_can_cost(queue: Engine) -> None:
    add(queue)
    ai, provider = make_ai(perfect(D04))
    work(queue, ai)
    [call] = rows(queue, LlmCall)
    assert call.cost_usd == prices.cost(MODEL, 5000, 1000)
    assert (call.status, call.is_worst_case, call.input_tokens) == ("ok", False, 5000)
    worst = worst_cost(provider.requests[0])
    for limit, calls in ((worst - Decimal("0.000001"), 0), (worst, 1)):
        add(queue, data=pdf_bytes(D04) + str(limit).encode())
        ai, provider = make_ai(perfect(D04), document_budget=limit)
        work(queue, ai)
        assert len(provider.requests) == calls


def test_the_daily_budget_is_per_client_and_indian_day(queue: Engine, owner_engine: Engine) -> None:
    other = add_org(owner_engine, "Other")
    limit = Decimal("0.02")
    with owner_engine.begin() as conn:
        spend = text(
            "INSERT INTO llm_calls (org_id, purpose, provider, model, prompt_version, status,"
            " cost_usd, is_worst_case, price_version, created_at) VALUES"
            " (:org, 'extraction', 'x', 'x', 'x', 'ok', :cost, false, 'x',"
            " (date_trunc('day', now() AT TIME ZONE 'Asia/Kolkata') AT TIME ZONE 'Asia/Kolkata')"
            " + CAST(:offset AS interval))"
        )
        conn.execute(spend, {"org": other, "cost": limit, "offset": "0"})
        conn.execute(spend, {"org": TEST_ORG, "cost": limit, "offset": "-1 second"})
    document = add(queue)
    work(queue, make_ai(perfect(D04), daily_budget=limit)[0])
    assert state(queue, document) == ("extracted", None)
    theirs = add(queue, org=other)
    # Two jobs: the first document's check is waiting too.
    work(queue, make_ai(daily_budget=limit)[0], times=2)
    assert state(queue, theirs, other) == ("failed", "budget_exceeded")


def test_a_timeout_may_be_billed_so_it_counts_with_its_worst_case(queue: Engine) -> None:
    add(queue)
    ai, provider = make_ai(down("timeout", billed=True))
    work(queue, ai)
    [call] = rows(queue, LlmCall)
    assert (call.status, call.is_worst_case) == ("timeout", True)
    assert call.cost_usd == worst_cost(provider.requests[0])


def test_a_worker_that_dies_during_the_call_leaves_its_cost(queue: Engine) -> None:
    def dies(request: LLMRequest) -> LLMResult:
        raise KeyboardInterrupt

    add(queue)
    with pytest.raises(KeyboardInterrupt):
        work(queue, make_ai(dies)[0])
    [call] = rows(queue, LlmCall)
    assert (call.status, call.is_worst_case) == ("started", True) and call.cost_usd > 0


# ---- G5: an answer that can't be used ----


def test_g5_bad_output_twice(queue: Engine) -> None:
    document = add(queue)
    broken = {k: v for k, v in perfect_answer(D04).items() if k != "grand_total"}
    ai, provider = make_ai(answered(broken), answered("{"))
    work(queue, ai)
    assert state(queue, document) == ("failed", "schema")
    assert job_of(queue, document).attempts == 1
    assert nothing_saved(queue)
    first, second = provider.requests
    assert "grand_total: missing" in str(second.content)
    assert "grand_total: missing" not in str(first.content)
    assert len(rows(queue, LlmCall)) == 2


def test_g5_the_second_answer_may_be_good(queue: Engine) -> None:
    document = add(queue)
    work(queue, make_ai(answered("{"), perfect(D04))[0])
    assert state(queue, document) == ("extracted", None)


@pytest.mark.parametrize("stop", ["max_tokens", "refusal", "schema_enforcement_failed"])
def test_an_answer_that_did_not_end_normally_is_never_used(queue: Engine, stop: str) -> None:
    document = add(queue)
    work(queue, make_ai(*[answered(perfect_answer(D04), stop)] * 2)[0])
    assert state(queue, document) == ("failed", "schema")
    assert nothing_saved(queue)


def test_the_second_call_counts_in_the_documents_budget(queue: Engine) -> None:
    document = add(queue)
    ai, provider = make_ai(
        LLMResult("{", "end_turn", 100_000, 10_000), document_budget=Decimal("0.016")
    )
    work(queue, ai)
    assert state(queue, document) == ("failed", "budget_exceeded")
    assert len(provider.requests) == 1


def test_retry_after_bad_output_asks_afresh(queue: Engine) -> None:
    document = add(queue)
    ai, provider = make_ai(answered("{"), answered("{"), perfect(D04))
    work(queue, ai)
    with queue.begin() as conn:
        conn.execute(text("UPDATE jobs SET status = 'queued'"))
    work(queue, ai)
    assert state(queue, document) == ("extracted", None)
    assert provider.requests[2] == provider.requests[0]


# ---- Traps ----


def test_an_answer_that_was_saved_is_never_paid_for_twice(
    queue: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    document = add(queue)
    ai, provider = make_ai(perfect(D04))

    def breaks(*args: object, **kwargs: object) -> None:
        raise jobs.TransientError

    with monkeypatch.context() as patched:
        patched.setattr(ingest, "save_reading", breaks)
        work(queue, ai)
    work(queue, ai)
    assert state(queue, document) == ("extracted", None)
    assert len(provider.requests) == 1 and len(rows(queue, LlmCall)) == 1


def test_no_transaction_is_open_during_the_call(queue: Engine) -> None:
    seen = []

    def look(request: LLMRequest) -> LLMResult:
        with queue.connect() as conn:
            seen.append(
                conn.scalar(
                    text(
                        "SELECT count(*) FROM pg_stat_activity WHERE usename = 'mizan_app'"
                        " AND state = 'idle in transaction' AND datname = current_database()"
                    )
                )
            )
        return perfect(D04)

    add(queue)
    work(queue, make_ai(look)[0])
    assert seen == [0]


def test_a_late_worker_saves_only_what_the_call_cost(queue: Engine) -> None:
    def slow(request: LLMRequest) -> LLMResult:
        with queue.begin() as conn:  # the lease ran out, and another worker took the job
            conn.execute(text("UPDATE jobs SET attempts = attempts + 1"))
        return perfect(D04)

    document = add(queue)
    work(queue, make_ai(slow)[0])
    assert nothing_saved(queue) and rows(queue, ExtractionRun) == []
    assert [call.status for call in rows(queue, LlmCall)] == ["ok"]
    assert job_of(queue, document).status == "running"  # still the other worker's


def test_the_lease_is_longer_than_the_slowest_job() -> None:
    reading = pdf.OPEN_SECONDS + pdf.MAX_PAGES * pdf.RENDER_SECONDS
    saving = 60
    slowest = timedelta(seconds=reading + 2 * (TIMEOUT_SECONDS + 5) + saving)
    assert worker.job_types(Ai())["ingest"].lease > slowest


def test_running_the_job_again_changes_nothing(queue: Engine) -> None:
    add(queue)
    ai, provider = make_ai(perfect(D04))
    work(queue, ai)
    before = {table: [row.id for row in rows(queue, table)] for table in TABLES}
    with queue.begin() as conn:
        conn.execute(text("UPDATE jobs SET status = 'queued'"))
    work(queue, ai)
    assert {table: [row.id for row in rows(queue, table)] for table in TABLES} == before
    assert len(provider.requests) == 1


def test_document_text_is_never_logged(queue: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("DEBUG")
    add(queue)
    broken = {**perfect_answer(D04), "lines": "UB-7724"}
    work(queue, make_ai(answered(broken), perfect(D04))[0])
    captured = capsys.readouterr()
    assert "external_call" in captured.out
    for secret in ("UB-7724", "Udaharan", "56,817", "x.pdf"):
        assert secret not in captured.out + captured.err
    with queue.connect() as conn:
        for table in ("jobs", "error_events"):
            saved = conn.scalar(text(f"SELECT json_agg({table})::text FROM {table}"))  # noqa: S608
            assert "UB-7724" not in (saved or "")
    calls = [{c.name: getattr(row, c.name) for c in LlmCall.__table__.columns}
             for row in rows(queue, LlmCall)]  # fmt: skip
    assert "UB-7724" not in json.dumps(calls, default=str)


# ---- Isolation, and history that can't be rewritten ----


def test_another_client_sees_nothing_and_cannot_link(queue: Engine, owner_engine: Engine) -> None:
    other = add_org(owner_engine, "Other")
    document = add(queue)
    work(queue, make_ai(perfect(D04))[0])
    for table in (*TABLES, LlmCall):
        assert rows(queue, table, other) == []
    [run] = rows(queue, ExtractionRun)
    [line, _] = rows(queue, ExtractedLine)
    [invoice] = rows(queue, Invoice)

    def links() -> list[Callable[[], object]]:
        cell: dict[str, Any] = {"position": 9, "page_no": 1, "evidence": "", "cells": {}}
        return [
            lambda: ExtractedField(run_id=run.id, name="x", confidence="low", needs_check=True),
            lambda: ExtractedLine(run_id=run.id, kind="line", **cell),
            lambda: Invoice(document_id=document, run_id=run.id),
            lambda: PurchaseOrder(document_id=document, run_id=run.id),
            lambda: GoodsReceipt(document_id=document, run_id=run.id),
            lambda: InvoiceLine(
                invoice_id=invoice.id, extracted_line_id=line.id, position=9, line_kind="item"
            ),
        ]

    for make in links():
        with Session(queue) as db:
            scope_to_org(db, other)
            db.add(make())
            with pytest.raises(IntegrityError, match="violates foreign key"):
                db.flush()


@pytest.mark.parametrize("table", ["extraction_runs", "extracted_fields", "extracted_lines"])
@pytest.mark.parametrize("statement", ["UPDATE {} SET id = id", "DELETE FROM {}"])
def test_what_was_read_can_never_be_changed(queue: Engine, table: str, statement: str) -> None:
    with Session(queue) as db, pytest.raises(ProgrammingError, match="permission denied"):
        db.execute(text(statement.format(table)))
