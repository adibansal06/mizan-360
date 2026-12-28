"""A person confirms or corrects what was read (policy, section 6; ARCHITECTURE F3).

Made-up perfect answers, changed where a test needs a doubt. Nothing here is a result of a real AI.
"""

import json
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text
from sqlalchemy.exc import IntegrityError, ProgrammingError
from sqlalchemy.orm import Session

from mizan import records, vendors, worker
from mizan.ai import Ai
from mizan.db import scope_to_org
from mizan.extraction.printed import is_printed
from mizan.logging import configure_logging
from mizan.models import (
    AuditEvent,
    Document,
    ExtractedLine,
    FieldCorrection,
    Invoice,
    ReconciliationRun,
)
from mizan.policy import Role
from mizan.reconciliation import runs
from tests.conftest import as_app, csrf, log_in
from tests.gold import perfect_answer
from tests.reading import add_read, check_all
from tests.test_decisions import decide, manager, org, read, result  # noqa: F401 - fixtures
from tests.test_documents import (  # noqa: F401 - fixtures
    URL,
    clerk,
    count,
    error_code,
    stranger,
)
from tests.test_runs import add_policy, vendor_confirmed  # noqa: F401 - a fixture

pytestmark = pytest.mark.usefixtures("users")
# ruff: noqa: F811 - fixtures of other modules

NOTHING = {"raw_text": "", "page": 0, "evidence": "", "null_reason": "illegible"}


def opened(client: TestClient, document: str) -> Any:
    response = client.get(f"{URL}/{document}")
    assert response.status_code == 200, response.text
    return response.json()


def change(name: str, value: str | None = None, row: int | None = None, **more: Any) -> Any:
    """A correction, or a confirmation if there is no value."""
    kind = more.pop("kind", "line")
    wanted: dict[str, Any] = {"name": name, "action": "confirm"}
    if value is not None:
        wanted |= {"action": "correct", "value": value, "reason": "Checked the paper copy"}
    if row is not None:
        wanted["line"] = {"kind": kind, "position": row}
    return {**wanted, **more}


def send(client: TestClient, document: str, *changes: Any, **more: Any) -> Any:
    headers = more.pop("headers", None) or csrf(client)
    version = more.pop("version", None) or opened(client, document)["version"]
    body = {"version": version, "changes": list(changes)}
    return client.patch(f"{URL}/{document}/fields", json=body, headers=headers)


def saved(app: FastAPI, client: TestClient, document: str, *changes: Any) -> Any:
    done = send(client, document, *changes)
    assert done.status_code == 200, done.text
    check_all(app.state.engine)
    return done.json()


def field(document: Any, name: str) -> Any:
    return next(each for each in document["fields"] if each["name"] == name)


def doubtful(name: str, *fields: str, reads: str = "words that aren't on the page") -> Any:
    """An answer whose evidence isn't found for these header fields."""
    answer = perfect_answer(name)
    for each in fields:
        answer[each] |= {"evidence": reads}
    return answer


def add(app: FastAPI, org: UUID, name: str, answer: Any = None) -> str:
    document = str(add_read(app.state.engine, name, org, answer))
    check_all(app.state.engine)
    return document


def why(client: TestClient, invoice: str) -> list[str]:
    return [r["code"] or r["rule"] for r in result(client, invoice)["run"]["reasons"]]


def rows(engine: Engine, table: Any) -> list[Any]:
    with Session(engine, expire_on_commit=False) as db:
        return list(db.scalars(select(table)))


# ---- 1 and 2. The value changes, the rules still run, and nothing is lost ----


def test_a_corrected_quantity_changes_the_result_and_keeps_what_was_read(
    app: FastAPI, org: UUID, clerk: TestClient, owner_engine: Engine
) -> None:
    invoice = read(app, org, "D04/po", "D04/grn-1", "D04/invoice")
    before = {row.id: row.cells for row in rows(owner_engine, ExtractedLine)}
    first = result(clerk, invoice)["run"]
    assert first["outcome"] == "MISMATCH"

    version = opened(clerk, invoice)["version"]
    shown = saved(app, clerk, invoice, change("qty", "100", row=1))
    cell = shown["lines"][0]["cells"]["qty"]
    assert (cell["value"], cell["confidence"], cell["raw_text"]) == (
        "100",
        "human_confirmed",
        "120",
    )
    assert (cell["needs_check"], cell["problem"]) == (False, None)
    made = cell["correction"]
    assert (made["action"], made["read_value"], made["by"], made["reason"]) == (
        "correct", "120", "Clerk", "Checked the paper copy",
    )  # fmt: skip
    assert made["at"]
    assert shown["version"] == version + 1

    now = result(clerk, invoice)["run"]
    assert (now["run_no"], now["lines"][0]["invoiced"]) == (2, "100")
    assert "QTY_VS_RECEIVED" not in why(clerk, invoice)
    old, new = sorted(
        (r for r in rows(owner_engine, ReconciliationRun) if str(r.id) in (first["id"], now["id"])),
        key=lambda r: r.run_no,
    )
    assert (old.outcome, old.snapshot["lines"][0]["qty"]) == ("MISMATCH", "120")
    assert new.snapshot["lines"][0]["qty"] == "100"
    assert {row.id: row.cells for row in rows(owner_engine, ExtractedLine)} == before
    [kept] = rows(owner_engine, FieldCorrection)
    assert (kept.name, kept.old_value, kept.new_value) == ("qty", "120", "100")
    assert kept.extracted_line_id in before


def test_a_wrong_correction_is_still_checked_by_the_rules(
    app: FastAPI, org: UUID, clerk: TestClient, vendor_confirmed: None
) -> None:
    invoice = read(app, org, "D01/po", "D01/grn-1", "D01/invoice")
    assert result(clerk, invoice)["run"]["outcome"] == "MATCHED"
    price = opened(clerk, invoice)["lines"][0]["cells"]["unit_price"]["value"]
    saved(app, clerk, invoice, change("unit_price", f"9{price}", row=1))
    assert result(clerk, invoice)["run"]["outcome"] == "MISMATCH"
    assert why(clerk, invoice) == ["LINE_ARITHMETIC", "PRICE_VARIANCE"]
    saved(app, clerk, invoice, change("unit_price", price, row=1))
    assert result(clerk, invoice)["run"]["outcome"] == "MATCHED"  # the latest correction counts


# ---- 3. The trust gate ----


def test_only_the_last_marked_field_lifts_the_trust_gate(
    app: FastAPI, org: UUID, clerk: TestClient, vendor_confirmed: None
) -> None:
    read(app, org, "D01/po", "D01/grn-1")
    answer = doubtful("D01/invoice", "document_number", "grand_total")
    invoice = add(app, org, "D01/invoice", answer)
    assert (opened(clerk, invoice)["status"], why(clerk, invoice)) == (
        "needs_review", ["TRUST_GATE"],
    )  # fmt: skip
    shown = saved(app, clerk, invoice, change("grand_total"))
    assert (shown["status"], why(clerk, invoice)) == ("needs_review", ["TRUST_GATE"])
    shown = saved(app, clerk, invoice, change("document_number"))
    assert (shown["status"], why(clerk, invoice)) == ("extracted", [])
    number = field(shown, "document_number")
    assert (number["confidence"], number["correction"]["found_on_page"]) == (
        "human_confirmed",
        True,
    )
    assert number["correction"]["reason"] is None


def test_a_confirmation_never_hides_a_worse_outcome_or_the_missing_checks(
    app: FastAPI, org: UUID, clerk: TestClient
) -> None:
    read(app, org, "D04/po", "D04/grn-1")
    invoice = add(app, org, "D04/invoice", doubtful("D04/invoice", "grand_total"))
    saved(app, clerk, invoice, change("grand_total"))
    assert result(clerk, invoice)["run"]["outcome"] == "MISMATCH"
    assert "TRUST_GATE" not in why(clerk, invoice)
    read(app, org, "D01/po", "D01/grn-1")
    other = add(app, org, "D01/invoice", doubtful("D01/invoice", "grand_total"))
    saved(app, clerk, other, change("grand_total"))
    assert result(clerk, other)["run"]["outcome"] == "NEEDS_REVIEW"
    assert why(clerk, other) == ["vendor_unconfirmed"]


def test_an_unreadable_page_keeps_the_document_in_review(
    app: FastAPI, org: UUID, clerk: TestClient, owner_engine: Engine
) -> None:
    """A row on that page could be missing, whatever a person confirms."""
    invoice = str(
        add_read(app.state.engine, "D01/invoice", org, doubtful("D01/invoice", "grand_total"))
    )
    with owner_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO document_pages (org_id, document_id, page_no, text,"
                " text_source, words, image) VALUES (:o, :d, 2, '', 'file', '[]', 'x')"
            ),
            {"o": org, "d": invoice},
        )
    check_all(app.state.engine)
    shown = saved(app, clerk, invoice, change("grand_total"))
    assert (shown["status"], shown["unreadable_pages"]) == ("needs_review", [2])
    assert "TRUST_GATE" in why(clerk, invoice)


def test_an_unsure_item_code_can_be_confirmed(
    app: FastAPI, org: UUID, clerk: TestClient, vendor_confirmed: None
) -> None:
    """It isn't marked, but a line without a sure item code can't be paired."""
    read(app, org, "D01/po", "D01/grn-1")
    answer = perfect_answer("D01/invoice")
    code = answer["lines"][0]["item_code"]
    answer["lines"][0]["item_code"] = "NOT-PRINTED"
    invoice = add(app, org, "D01/invoice", answer)
    assert "line_unpaired" in why(clerk, invoice)
    saved(app, clerk, invoice, change("item_code", code, row=1))
    assert "line_unpaired" not in why(clerk, invoice)


# ---- 4. Two people at once ----


def test_two_people_with_the_same_version(
    app: FastAPI, org: UUID, clerk: TestClient, manager: TestClient, owner_engine: Engine
) -> None:
    invoice = read(app, org, "D04/invoice")
    both = [change("qty", "100", row=1), change("due_date", "2026-10-01")]
    with ThreadPoolExecutor(2) as pool:
        done = [
            pool.submit(send, browser, invoice, *both, version=opened(clerk, invoice)["version"])
            for browser in (clerk, manager)
        ]
        answers = [future.result(timeout=30) for future in done]
    assert sorted(a.status_code for a in answers) == [200, 409]
    late = next(a for a in answers if a.status_code == 409)
    assert error_code(late) == "document_changed"
    assert count(owner_engine, "field_corrections") == 2


def test_all_fields_are_saved_or_none(
    app: FastAPI, org: UUID, clerk: TestClient, owner_engine: Engine
) -> None:
    invoice = read(app, org, "D04/invoice")
    version = opened(clerk, invoice)["version"]
    refused = send(clerk, invoice, change("qty", "100", row=1), change("due_date", "01/10/2026"))
    assert (refused.status_code, error_code(refused)) == (422, "invalid_fields")
    assert refused.json()["error"]["details"] == [{"field": "due_date", "problem": "invalid_date"}]
    assert count(owner_engine, "field_corrections") == 0
    assert opened(clerk, invoice)["version"] == version
    assert opened(clerk, invoice)["lines"][0]["cells"]["qty"]["value"] == "120"


# ---- 5. What a correction sets off ----


def test_a_new_order_number_checks_the_invoices_of_both_orders(
    app: FastAPI, org: UUID, clerk: TestClient
) -> None:
    """The receipt of D04 belonged to D13's order all along."""
    ours = read(app, org, "D04/po", "D04/grn-1", "D04/invoice")
    theirs = read(app, org, "D13/po", "D13/invoice-1")
    assert "awaiting_receipt" in why(clerk, theirs) and "awaiting_receipt" not in why(clerk, ours)
    receipt = next(
        d["id"] for d in clerk.get(URL, params={"doc_type": "goods_receipt"}).json()["items"]
    )
    number = perfect_answer("D13/po")["document_number"]["raw_text"]
    done = send(clerk, receipt, change("po_reference", number))
    assert done.status_code == 200, done.text
    for invoice in (ours, theirs):
        assert opened(clerk, invoice)["check_status"] == "waiting"
    check_all(app.state.engine)
    assert "awaiting_receipt" in why(clerk, ours)
    assert "receipt_unclear" in why(clerk, theirs)
    # Back again: a second correction needs new job keys.
    saved(app, clerk, receipt, change("po_reference", "NIS-PO-2318"))
    assert "awaiting_receipt" not in why(clerk, ours)


def test_correcting_the_order_itself_moves_it(app: FastAPI, org: UUID, clerk: TestClient) -> None:
    order = read(app, org, "D04/po")
    invoice = read(app, org, "D04/grn-1", "D04/invoice")
    saved(app, clerk, order, change("document_number", "NIS-PO-9999"))
    assert "awaiting_classification" in why(clerk, invoice)
    assert opened(clerk, order)["document_number"] == "NIS-PO-9999"


def test_the_document_itself_always_gets_a_job(
    app: FastAPI, org: UUID, clerk: TestClient, owner_engine: Engine
) -> None:
    order = read(app, org, "D04/po")  # and no invoice for it
    before = count(owner_engine, "jobs")
    assert send(clerk, order, change("document_number", "NIS-PO-9999")).status_code == 200
    assert count(owner_engine, "jobs") == before + 1
    assert opened(clerk, order)["check_status"] == "waiting"


def test_corrections_lock_both_orders_in_one_sequence(
    app: FastAPI, org: UUID, clerk: TestClient, manager: TestClient
) -> None:
    """Two receipts change places. Each needs both orders."""
    a, b = read(app, org, "D04/grn-1"), read(app, org, "D13/grn-1")
    numbers = [opened(clerk, d)["fields"] for d in (a, b)]
    one, two = (next(f["value"] for f in n if f["name"] == "po_reference") for n in numbers)
    with ThreadPoolExecutor(2) as pool:
        done = [
            pool.submit(send, clerk, a, change("po_reference", two)),
            pool.submit(send, manager, b, change("po_reference", one)),
        ]
        assert [future.result(timeout=30).status_code for future in done] == [200, 200]


def test_a_check_that_waited_while_the_number_changed_does_nothing(
    app: FastAPI, org: UUID, clerk: TestClient, owner_engine: Engine
) -> None:
    """It holds the lock of the old order. The correction has queued a new check."""
    invoice = read(app, org, "D04/po", "D04/grn-1", "D04/invoice")
    engine = app.state.engine
    with Session(engine) as db, db.begin():
        scope_to_org(db, org)
        vendors.check_documents(db, org, {UUID(invoice)})
    number = "NIS-PO-9999"
    with ThreadPoolExecutor(1) as pool:
        with Session(engine) as db, db.begin():
            scope_to_org(db, org)
            runs.lock_order_of(db, db.get_one(Document, UUID(invoice)))
            job = pool.submit(worker.run_once, engine, worker.job_types(Ai()))
            for _ in range(100):
                waiting = text(
                    "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted"
                )
                if db.scalar(waiting):
                    break
                db.execute(text("SELECT pg_sleep(0.1)"))
            assert db.scalar(waiting) == 1
            db.execute(
                text("UPDATE invoices SET po_reference = :n WHERE document_id = :d"),
                {"n": number, "d": invoice},
            )
        assert job.result(timeout=30) is True
    assert result(clerk, invoice)["run"]["run_no"] == 1


# ---- 7. After a decision ----


def test_a_decided_invoice_cannot_be_corrected_but_its_order_can(
    app: FastAPI, org: UUID, clerk: TestClient, manager: TestClient, owner_engine: Engine
) -> None:
    """A rejected invoice was never paid, and its result keeps the values it was based on."""
    order = read(app, org, "D04/po")
    receipt = read(app, org, "D04/grn-1")
    invoice = read(app, org, "D04/invoice")
    assert decide(manager, invoice, decision="hold").status_code == 201
    saved(app, clerk, invoice, change("due_date", "2026-10-01"))  # a hold isn't final
    assert decide(manager, invoice).status_code == 201
    refused = send(clerk, invoice, change("qty", "100", row=1))
    assert (refused.status_code, error_code(refused)) == (409, "already_decided")
    number = result(clerk, invoice)["run"]["run_no"]
    saved(app, clerk, order, change("qty", "100", row=1))
    saved(app, clerk, receipt, change("accepted_qty", "90", row=1))
    assert result(clerk, invoice)["run"]["run_no"] == number


# ---- 8. Who may ----


def test_who_may_correct(
    app: FastAPI, org: UUID, clerk: TestClient, manager: TestClient, stranger: TestClient,
    owner_engine: Engine, use_key: Any,
) -> None:  # fmt: skip
    invoice = read(app, org, "D04/invoice")
    wanted = change("qty", "100", row=1)
    assert send(stranger, invoice, wanted, version=1).status_code == 404
    admin = TestClient(app)
    log_in(admin, "admin")
    assert error_code(send(admin, invoice, wanted)) == "forbidden"
    use_key(org)
    program = TestClient(app)
    refused = send(program, invoice, wanted, version=1, headers=as_app())
    assert (refused.status_code, error_code(refused)) == (403, "human_required")
    assert count(owner_engine, "field_corrections") == 0
    assert send(manager, invoice, wanted).status_code == 200


def test_a_correction_can_never_be_changed_or_cross_clients(
    app: FastAPI, org: UUID, clerk: TestClient, stranger: TestClient, owner_engine: Engine
) -> None:
    invoice = read(app, org, "D04/invoice")
    saved(app, clerk, invoice, change("qty", "100", row=1))
    engine = app.state.engine
    for statement in ("UPDATE {} SET new_value = '1'", "DELETE FROM {}", "TRUNCATE {}"):
        with Session(engine) as db, pytest.raises(ProgrammingError, match="permission denied"):
            db.execute(text(statement.format("field_corrections")))
    [made] = rows(owner_engine, FieldCorrection)
    with owner_engine.connect() as conn:
        other, person = conn.execute(
            text("SELECT org_id, id FROM users WHERE username = 'stranger'")
        ).one()
    values = {
        name: getattr(made, name)
        for name in ("document_id", "run_id", "extracted_line_id", "name", "action", "old_value",
                     "new_value", "found_on_page", "reason")
    }  # fmt: skip
    with Session(engine) as db:
        scope_to_org(db, other)
        assert db.scalars(select(FieldCorrection)).all() == []
        db.add(FieldCorrection(**values, corrected_by=person, document_version=9))
        with pytest.raises(IntegrityError, match="violates foreign key"):
            db.flush()
    with Session(engine) as db:  # a correction needs a reason, also in the database
        scope_to_org(db, org)
        bare = {**values, "reason": " ", "corrected_by": made.corrected_by}
        db.add(FieldCorrection(**bare, document_version=9))
        with pytest.raises(IntegrityError, match="ck_field_corrections"):
            db.flush()


def test_a_type_in_question_or_an_unread_document_cannot_be_corrected(
    app: FastAPI, org: UUID, clerk: TestClient, owner_engine: Engine
) -> None:
    answer = {**perfect_answer("D01/invoice"), "detected_type": "purchase_order"}
    document = add(app, org, "D01/invoice", answer)
    refused = send(clerk, document, change("grand_total"))
    assert (refused.status_code, error_code(refused)) == (409, "type_in_question")
    with owner_engine.begin() as conn:
        conn.execute(text("UPDATE documents SET detected_type = NULL"))
    assert error_code(send(clerk, document, change("grand_total"))) == "not_read_yet"


# ---- 9. The list and the search ----


def test_the_list_and_the_search_show_the_corrected_number(
    app: FastAPI, org: UUID, clerk: TestClient
) -> None:
    invoice = read(app, org, "D04/invoice")
    saved(app, clerk, invoice, change("document_number", "UB-7742"),
          change("vendor_name", "Another Name Ltd"))  # fmt: skip

    def found(q: str) -> list[tuple[str, str]]:
        items = clerk.get(URL, params={"q": q}).json()["items"]
        return [(item["document_number"], item["vendor_name"]) for item in items]

    assert found("ub-7742") == found("another name") == [("UB-7742", "Another Name Ltd")]
    assert found("UB-7724") == []


# ---- 10. No values in logs and audit events ----


def test_logs_and_audit_events_contain_no_values(
    app: FastAPI, org: UUID, clerk: TestClient, owner_engine: Engine,
    capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    configure_logging("DEBUG")
    invoice = read(app, org, "D04/invoice")
    reason = "It says SECRET-777 on paper"
    saved(app, clerk, invoice, change("document_number", "UB-SECRET-1", reason=reason),
          change("qty", "98765", row=1))  # fmt: skip
    send(clerk, invoice, change("due_date", "SECRET-DATE"))
    with Session(owner_engine) as db:
        events = db.scalars(select(AuditEvent)).all()
        [event] = [e for e in events if e.action == "document.fields_corrected"]
        shown = json.dumps([[e.before, e.after] for e in events])
    assert event.after is not None and [
        (f["field"], f["action"]) for f in event.after["fields"]
    ] == [("document_number", "correct"), ("line.1.qty", "correct")]
    logs = capsys.readouterr()
    for secret in ("SECRET", "98765", "UB-7724"):
        assert secret not in shown + logs.out + logs.err


# ---- What can be typed ----


@pytest.mark.parametrize(
    ("wanted", "problem"),
    [
        (change("vendor_gstin", "06ZQDCU0000D1ZX"), "invalid_gstin"),
        (change("due_date", "23/09/2026"), "invalid_date"),  # clear, but not the agreed form
        (change("due_date", "2026-02-30"), "invalid_date"),
        (change("grand_total", "1.234,50"), "ambiguous_amount"),
        (change("grand_total", "lots"), "invalid_amount"),
        (change("qty", "ten", row=1), "invalid_quantity"),
        (change("qty", "120", row=1), "same_value"),
        (change("qty", "120.00", row=1), "same_value"),
        (change("qty", "  ", row=1), "value_required"),
        (change("qty", "100", row=1, reason=" "), "reason_required"),
        (change("qty", "100", row=9), "no_such_field"),
        (change("colour", "red"), "no_such_field"),
        (change("discount"), "nothing_to_confirm"),
        (change("due_date", extra="x"), None),
        (change("document_number", action="not_printed", reason="x"), "must_be_printed"),
        (change("document_date", action="not_printed", reason="x"), "must_be_printed"),
        (change("grand_total", action="not_printed", reason="x"), "must_be_printed"),
        (change("qty", row=1, action="not_printed", reason="x"), "must_be_printed"),
        (change("unit", row=1, action="not_printed", reason="x"), "must_be_printed"),
        (change("due_date", action="not_printed"), "reason_required"),  # it was read
    ],
)
def test_what_is_refused(
    app: FastAPI, org: UUID, clerk: TestClient, owner_engine: Engine, wanted: Any,
    problem: str | None,
) -> None:  # fmt: skip
    invoice = str(add_read(app.state.engine, "D04/invoice", org))
    refused = send(clerk, invoice, wanted)
    assert refused.status_code == 422, refused.text
    if problem:
        [detail] = refused.json()["error"]["details"]
        assert detail["problem"] == problem
        assert detail["field"].endswith(wanted["name"])
    twice = send(clerk, invoice, change("due_date"), change("due_date"))
    assert twice.json()["error"]["details"][0]["problem"] == "twice"
    assert count(owner_engine, "field_corrections") == 0


def test_a_value_that_is_not_certain_can_only_be_corrected(
    app: FastAPI, org: UUID, clerk: TestClient
) -> None:
    invoice = add(app, org, "D07/invoice")  # 08/09/2026
    refused = send(clerk, invoice, change("document_date"))
    assert refused.json()["error"]["details"][0]["problem"] == "nothing_to_confirm"
    shown = saved(app, clerk, invoice, change("document_date", "2026-09-08"))
    date = field(shown, "document_date")
    assert (date["value"], date["raw_text"], shown["status"]) == (
        "2026-09-08", "08/09/2026", "extracted",
    )  # fmt: skip
    assert date["correction"]["found_on_page"] is True


def test_a_field_that_is_not_printed(
    app: FastAPI, org: UUID, clerk: TestClient, owner_engine: Engine
) -> None:
    answer = {**perfect_answer("D04/invoice"), "vendor_gstin": NOTHING}
    invoice = add(app, org, "D04/invoice", answer)
    assert "TRUST_GATE" in why(clerk, invoice)
    shown = saved(app, clerk, invoice, change("vendor_gstin", action="not_printed"))
    gstin = field(shown, "vendor_gstin")
    assert (gstin["value"], gstin["confidence"], gstin["problem"]) == (
        None, "human_confirmed", "not_printed",
    )  # fmt: skip
    assert (shown["status"], gstin["correction"]["found_on_page"]) == ("extracted", None)
    assert "TRUST_GATE" not in why(clerk, invoice)
    # What was read can also be taken away, with a reason. Then it names no order.
    saved(
        app, clerk, invoice, change("po_reference", action="not_printed", reason="A phone number")
    )
    [row] = rows(owner_engine, Invoice)
    assert (row.po_reference, "awaiting_classification" in why(clerk, invoice)) == (None, True)


def test_without_a_total_tax_each_tax_must_be_sure(
    app: FastAPI, org: UUID, clerk: TestClient
) -> None:
    """Saying that no total tax is printed makes each printed tax critical."""
    answer = perfect_answer("D04/invoice")
    igst = answer["igst"]
    answer["tax_total"] = dict(igst)
    answer["igst"] = igst | {"evidence": "words that aren't on the page"}
    invoice = add(app, org, "D04/invoice", answer)
    assert opened(clerk, invoice)["status"] == "extracted"
    shown = saved(app, clerk, invoice, change("tax_total", action="not_printed", reason="No total"))
    assert (shown["status"], field(shown, "igst")["needs_check"]) == ("needs_review", True)


# ---- 3 of the request. Typed, but not on the page ----


def test_a_value_nobody_can_see_on_the_page_is_marked_on_both_screens(
    app: FastAPI, org: UUID, clerk: TestClient
) -> None:
    read(app, org, "D04/po")
    receipt = read(app, org, "D04/grn-1")
    invoice = read(app, org, "D04/invoice")
    saved(app, clerk, invoice, change("qty", "100", row=1), change("due_date", "2026-08-26"))
    shown = opened(clerk, invoice)
    assert shown["lines"][0]["cells"]["qty"]["correction"]["found_on_page"] is False
    assert field(shown, "due_date")["correction"]["found_on_page"] is True
    saved(app, clerk, receipt, change("accepted_qty", "99", row=1))
    marks = result(clerk, invoice)["by_people"]
    both = ["changed", "not_on_page"]
    assert [(m["document_id"], m["line"], m["name"], m["marks"], m["by"]) for m in marks] == [
        (invoice, 1, "qty", both, "Clerk"),
        (receipt, 1, "accepted_qty", both, "Clerk"),
    ]
    assert result(clerk, invoice)["run"]["outcome"] == "MISMATCH"  # it marks, and blocks nothing


def test_confirming_a_value_that_is_not_on_the_page_gets_the_same_mark(
    app: FastAPI, org: UUID, clerk: TestClient
) -> None:
    answer = perfect_answer("D04/invoice")
    answer["grand_total"] |= {"raw_text": "56,999.00", "evidence": "56,999.00"}
    invoice = add(app, org, "D04/invoice", answer)
    shown = saved(app, clerk, invoice, change("grand_total"))
    assert field(shown, "grand_total")["correction"]["found_on_page"] is False
    [mark] = result(clerk, invoice)["by_people"]
    assert (mark["name"], mark["marks"], mark["line"]) == ("grand_total", ["not_on_page"], None)
    assert (mark["read_value"], mark["value"], mark["reason"]) == ("56999.00", "56999.00", None)


# ---- What the result says about changed values ----


def test_a_changed_value_is_on_the_result_even_if_it_is_printed_elsewhere(
    app: FastAPI, org: UUID, clerk: TestClient, owner_engine: Engine
) -> None:
    """60 is printed too, but in row 2. The mismatch goes away, so the result must say why."""
    invoice = read(app, org, "D04/po", "D04/grn-1", "D04/invoice")
    saved(app, clerk, invoice, change("qty", "60", row=1, reason="Told by phone"))
    assert "QTY_VS_RECEIVED" not in why(clerk, invoice)
    assert result(clerk, invoice)["by_people"] == [
        {
            "document_id": invoice, "document_type": "invoice", "document_number": "UB-7724",
            "kind": "line", "line": 1, "name": "qty", "marks": ["changed"], "raw_text": "120",
            "read_value": "120", "value": "60", "by": "Clerk", "reason": "Told by phone",
        }
    ]  # fmt: skip
    for event in rows(owner_engine, AuditEvent):
        assert "Told by phone" not in json.dumps([event.before, event.after])


def test_a_read_gstin_that_is_said_not_to_be_printed_is_on_the_result(
    app: FastAPI, org: UUID, clerk: TestClient
) -> None:
    invoice = read(app, org, "D04/po", "D04/grn-1", "D04/invoice")
    gstin = field(opened(clerk, invoice), "vendor_gstin")["value"]
    saved(app, clerk, invoice, change("vendor_gstin", action="not_printed", reason="A stamp"))
    [mark] = result(clerk, invoice)["by_people"]
    assert (mark["name"], mark["marks"], mark["read_value"], mark["value"], mark["reason"]) == (
        "vendor_gstin", ["changed", "not_printed"], gstin, None, "A stamp",
    )  # fmt: skip


@pytest.mark.parametrize("action", ["correct", "not_printed"])
def test_settling_a_text_that_was_not_certain_is_on_the_result(
    app: FastAPI, org: UUID, clerk: TestClient, action: str
) -> None:
    answer = perfect_answer("D04/invoice")
    right = answer["vendor_gstin"]["raw_text"]
    misread = right[:-1] + ("A" if right[-1] != "A" else "B")
    answer["vendor_gstin"] |= {"raw_text": misread, "evidence": misread}
    invoice = add(app, org, "D04/invoice", answer)
    value = {"value": right} if action == "correct" else {}
    saved(app, clerk, invoice, change("vendor_gstin", action=action, reason="Looked", **value))
    [mark] = result(clerk, invoice)["by_people"]
    assert (mark["marks"], mark["raw_text"], mark["read_value"], mark["value"]) == (
        ["changed"] if value else ["changed", "not_printed"], misread, None, value.get("value"),
    )  # fmt: skip


@pytest.mark.parametrize("back", ["120", "120.00"])
def test_a_value_that_was_put_back_is_not_on_the_result(
    app: FastAPI, org: UUID, clerk: TestClient, back: str
) -> None:
    invoice = read(app, org, "D04/po", "D04/grn-1", "D04/invoice")
    saved(app, clerk, invoice, change("qty", "60", row=1))
    saved(app, clerk, invoice, change("qty", back, row=1))
    assert result(clerk, invoice)["by_people"] == []


def test_confirming_a_changed_value_still_names_who_changed_it(
    app: FastAPI, org: UUID, clerk: TestClient, manager: TestClient
) -> None:
    invoice = read(app, org, "D04/po", "D04/grn-1", "D04/invoice")
    saved(app, clerk, invoice, change("qty", "60", row=1, reason="Told by phone"))
    saved(app, manager, invoice, change("qty", row=1))
    [mark] = result(manager, invoice)["by_people"]
    assert (mark["marks"], mark["by"], mark["reason"]) == (["changed"], "Clerk", "Told by phone")


def test_a_changed_buyer_gstin_is_on_the_result(app: FastAPI, org: UUID, clerk: TestClient) -> None:
    """It isn't critical, but a supplier's GSTIN that equals it isn't used to find the vendor."""
    invoice = read(app, org, "D04/po", "D04/grn-1", "D04/invoice")
    shown = opened(clerk, invoice)
    buyer, supplier = (field(shown, name)["value"] for name in ("buyer_gstin", "vendor_gstin"))
    saved(app, clerk, invoice, change("buyer_gstin"))  # confirmed, and nothing changed
    assert result(clerk, invoice)["by_people"] == []
    saved(app, clerk, invoice, change("buyer_gstin", supplier))  # printed on this page too
    [mark] = result(clerk, invoice)["by_people"]
    assert (mark["name"], mark["marks"], mark["read_value"], mark["value"]) == (
        "buyer_gstin", ["changed"], buyer, supplier,
    )  # fmt: skip


def test_a_missing_critical_field_said_not_to_be_printed_is_on_the_result(
    app: FastAPI, org: UUID, clerk: TestClient
) -> None:
    missing = {name: NOTHING for name in ("po_reference", "buyer_gstin", "due_date")}
    invoice = add(app, org, "D04/invoice", {**perfect_answer("D04/invoice"), **missing})
    assert "TRUST_GATE" in why(clerk, invoice)
    saved(app, clerk, invoice, *(change(name, action="not_printed") for name in missing))
    assert "TRUST_GATE" not in why(clerk, invoice)
    [mark] = result(clerk, invoice)["by_people"]  # the other two aren't critical
    assert (mark["name"], mark["marks"], mark["by"]) == ("po_reference", ["not_printed"], "Clerk")
    assert (mark["raw_text"], mark["read_value"], mark["value"]) == (None, None, None)


def test_only_changes_that_can_change_the_result_are_on_it(
    app: FastAPI, org: UUID, clerk: TestClient
) -> None:
    order = read(app, org, "D04/po")
    invoice = read(app, org, "D04/grn-1", "D04/invoice")
    # Both are printed on the page. The due date isn't compared with anything.
    saved(app, clerk, invoice, change("due_date", "2026-08-26"))
    saved(app, clerk, order, change("item_code", "BR-6206-2RS", row=1))
    [mark] = result(clerk, invoice)["by_people"]
    assert (mark["document_type"], mark["name"], mark["marks"]) == (
        "purchase_order", "item_code", ["changed"],
    )  # fmt: skip


PAGE = [
    "Invoice no INV-0045 dated 05/09/2026, due 28-Aug-2026. BR-6205-2RS 5 Nos 1 Sep 2026",
    "Total ₹1,23,456.50 less (-) 20.00 round off -0.40 at 18% Punjab (03)",
    "29AAAAA0000A1Z5 Service",
]


@pytest.mark.parametrize(
    ("kind", "value", "expected"),
    [
        ("money", "123456.50", True), ("money", "123456.5", True), ("money", "56.50", False),
        ("money", "-0.40", True), ("money", "0.40", False), ("money", "-20", True),
        ("quantity", "5", True), ("quantity", "6205", False), ("quantity", "45", False),
        ("rate", "18", True), ("price", "18.0", True),
        ("date", "2026-09-05", True), ("date", "2026-05-09", True), ("date", "2026-08-28", True),
        ("date", "2026-09-01", True), ("date", "2026-09-28", False),
        ("text", "inv-0045", True), ("text", "INV-004", False), ("text", "INV-45", False),
        ("gstin", "29AAAAA0000A1Z5", True), ("gstin", "29AAAAA0000A1Z6", False),
        ("place", "03", True), ("place", "05", False), ("currency", "INR", True),
        ("currency", "USD", False), ("supply", "service", True), ("supply", "goods", False),
    ],
)  # fmt: skip
def test_is_it_printed(kind: str, value: str, expected: bool) -> None:
    assert is_printed(PAGE, kind, value) is expected


# ---- Goods or service ----


def test_only_a_finance_manager_can_make_an_order_line_a_service(
    app: FastAPI, org: UUID, clerk: TestClient, manager: TestClient, owner_engine: Engine
) -> None:
    order = read(app, org, "D04/po")
    invoice = read(app, org, "D04/invoice")
    assert "awaiting_receipt" in why(clerk, invoice)
    wanted = change("goods_or_service", "service", row=1)
    refused = send(clerk, order, wanted)
    assert (refused.status_code, error_code(refused)) == (403, "manager_required")
    assert count(owner_engine, "field_corrections") == 0
    saved(app, manager, order, wanted, change("goods_or_service", "services", row=2))
    assert "awaiting_receipt" not in why(clerk, invoice)
    marks = result(clerk, invoice)["by_people"]
    every = ["changed", "not_on_page", "made_a_service"]
    assert [(m["document_id"], m["line"], m["marks"], m["by"]) for m in marks] == [
        (order, 1, every, "Manager"), (order, 2, every, "Manager"),
    ]  # fmt: skip
    saved(app, clerk, order, change("goods_or_service", "goods", row=1))  # the safe direction
    assert "awaiting_receipt" in why(clerk, invoice)


# ---- Who corrected a critical field ----


def test_who_corrected_or_confirmed_a_critical_field(
    app: FastAPI, org: UUID, clerk: TestClient, manager: TestClient, users: dict[Role, UUID]
) -> None:
    receipt = read(app, org, "D04/grn-1")
    invoice = read(app, org, "D04/invoice")

    def people() -> set[UUID]:
        with Session(app.state.engine) as db:
            scope_to_org(db, org)
            row = db.scalars(select(Invoice)).one()
            return records.who_settled_critical_fields(db, row)

    saved(app, clerk, invoice, change("due_date", "2026-10-01"), change("description", "x", row=1))
    saved(app, clerk, receipt, change("accepted_qty", "120", row=1))  # not the invoice itself
    assert people() == set()
    saved(app, clerk, invoice, change("igst"))  # no total tax is printed, so it counts
    assert people() == {users[Role.CLERK]}
    saved(app, manager, invoice, change("qty", "100", row=1))
    saved(app, clerk, invoice, change("qty", "110", row=1))  # the manager stays on the list
    assert people() == {users[Role.CLERK], users[Role.MANAGER]}


# ---- The version ----


def test_the_version_goes_up_with_every_change(
    app: FastAPI, org: UUID, clerk: TestClient, owner_engine: Engine
) -> None:
    answer = {**perfect_answer("D04/invoice"), "detected_type": "purchase_order"}
    document = str(add_read(app.state.engine, "D04/invoice", org, answer))
    seen = [opened(clerk, document)["version"]]
    choice = clerk.post(f"{URL}/{document}/type", json={"doc_type": "invoice"}, headers=csrf(clerk))
    assert choice.status_code == 202
    seen.append(opened(clerk, document)["version"])
    assert seen[1] > seen[0]
    before = count(owner_engine, "vendors")
    linked = str(add_read(app.state.engine, "D01/invoice", org))
    first = opened(clerk, linked)["version"]
    while worker.run_once(app.state.engine, worker.job_types(Ai())):
        pass
    assert count(owner_engine, "vendors") > before
    assert opened(clerk, linked)["version"] > first


# ---- No decision while a check is waiting ----


def test_no_decision_while_any_document_of_the_order_waits_for_a_check(
    app: FastAPI, org: UUID, clerk: TestClient, manager: TestClient, owner_engine: Engine
) -> None:
    receipt = read(app, org, "D04/po", "D04/grn-1")
    invoice = read(app, org, "D04/invoice")
    elsewhere = read(app, org, "D01/invoice")
    run = result(clerk, invoice)["run"]["id"]
    with Session(app.state.engine) as db, db.begin():
        scope_to_org(db, org)
        vendors.check_documents(db, org, {UUID(receipt)})  # only its own job
    for status in ("queued", "running"):
        with owner_engine.begin() as conn:
            conn.execute(
                text(
                    "UPDATE jobs SET status = :s, locked_until = CASE :s WHEN 'running' THEN"
                    " now() + interval '1 hour' END WHERE status IN ('queued', 'running')"
                ),
                {"s": status},
            )
        assert opened(clerk, invoice)["check_status"] == "waiting"
        for decision in ("hold", "reject"):
            refused = decide(manager, invoice, decision=decision, run_id=run)
            assert (refused.status_code, error_code(refused)) == (409, "check_waiting")
    assert decide(manager, elsewhere, decision="hold").status_code == 201


def test_a_check_that_failed_for_good_can_be_tried_again_from_the_invoice(
    app: FastAPI, org: UUID, clerk: TestClient, manager: TestClient, owner_engine: Engine
) -> None:
    receipt = read(app, org, "D04/po", "D04/grn-1")
    invoice = read(app, org, "D04/invoice")
    with owner_engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE jobs SET status = 'failed', updated_at = now()"
                " WHERE payload ->> 'document_id' = :d"
            ),
            {"d": receipt},
        )
    assert opened(clerk, invoice)["check_status"] == "failed"
    refused = decide(manager, invoice, decision="hold")
    assert (refused.status_code, error_code(refused)) == (409, "check_failed")
    retry = clerk.post(f"{URL}/{invoice}/retry", headers=csrf(clerk))
    assert retry.status_code == 202, retry.text
    check_all(app.state.engine)
    assert opened(clerk, invoice)["check_status"] == "done"
    assert decide(manager, invoice, decision="hold").status_code == 201


def test_a_later_check_of_the_order_makes_up_for_a_failed_one(
    app: FastAPI, org: UUID, clerk: TestClient, manager: TestClient, owner_engine: Engine
) -> None:
    receipt = read(app, org, "D04/po", "D04/grn-1")
    with owner_engine.begin() as conn:
        conn.execute(text("UPDATE jobs SET status = 'failed', updated_at = now()"))
    invoice = read(app, org, "D04/invoice")
    assert opened(clerk, invoice)["check_status"] == "done"
    assert receipt and decide(manager, invoice, decision="hold").status_code == 201
