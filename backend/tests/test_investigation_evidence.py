"""The evidence for an explanation: what code collects for each reason, and what it says is missing.

The readings are made up from the gold files, never an AI's.
"""

from collections.abc import Sequence
from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from mizan import records, vendors
from mizan.db import scope_to_org
from mizan.investigation import evidence
from mizan.investigation.evidence import Pack, ResultChanged, Value
from mizan.investigation.questions import QUESTIONS
from mizan.models import Document, FieldCorrection, Invoice, ReconciliationRun, User
from mizan.reconciliation import runs
from mizan.search import Answer, Found, Way
from tests.conftest import TEST_ORG
from tests.gold import perfect_answer
from tests.reading import add_read, check_all
from tests.test_runs import org, vendor_confirmed  # noqa: F401 - fixtures

pytestmark = pytest.mark.usefixtures("org")


class FakeSearch:
    """Answers every question with one section, and remembers what was asked."""

    def __init__(self, found: bool = True, keyword_only: bool = False) -> None:
        self.found, self.keyword_only = found, keyword_only
        self.asked: list[tuple[str, UUID | None, date]] = []
        self.document_id = uuid4()

    def __call__(self, question: str, vendor_id: UUID | None, on: date) -> Answer:
        self.asked.append((question, vendor_id, on))
        section = Found(
            chunk_id=uuid4(), document_id=self.document_id, title="Matching Policy", version=2,
            valid_from=date(2026, 4, 1), valid_to=None, vendor_id=None, page_no=2,
            heading="5. Quantity", text="Call +91 98765 43210 or write to a@b.example.",
            found_by=Way.BOTH,
        )  # fmt: skip
        return Answer([section] if self.found else [], keyword_only=self.keyword_only)


def add_case(
    engine: Engine, case: str, files: Sequence[str], answers: dict[str, Any] | None = None
) -> UUID:
    """The last file is the invoice in question. Gives its id."""
    answers = answers or {}
    ids = [add_read(engine, f"{case}/{f}", TEST_ORG, answers.get(f)) for f in files]
    check_all(engine)
    return ids[-1]


def collect(engine: Engine, document: UUID, find: Any = None) -> Pack:
    with Session(engine) as db:
        scope_to_org(db, TEST_ORG)
        invoice = db.scalars(select(Invoice).where(Invoice.document_id == document)).one()
        run = runs.current(db, invoice.id)
        assert run is not None
        return evidence.with_policies(evidence.gather(db, invoice, run), find or FakeSearch())


def correct_quantity(engine: Engine, document_id: UUID, value: str) -> None:
    """As a person does it on the document's page, in line 1."""
    with Session(engine) as db, db.begin():
        scope_to_org(db, TEST_ORG)
        person = User(org_id=TEST_ORG, username=f"p{uuid4().hex}", display_name="P", role="clerk",
                      password_hash="x")  # fmt: skip
        db.add(person)
        invoice = db.scalars(select(Invoice).where(Invoice.document_id == document_id)).one()
        row = records.values_of(db, invoice.run_id).rows[0]
        document = db.get_one(Document, document_id)
        records.new_version(document)
        db.flush()
        db.refresh(document)
        db.add(
            FieldCorrection(
                document_id=document_id, run_id=invoice.run_id, extracted_line_id=row.id,
                name="qty", action="correct", old_value=row.cells["qty"].value, new_value=value,
                found_on_page=False, reason="Miscounted", corrected_by=person.id,
                document_version=document.version,
            )
        )  # fmt: skip
        db.flush()
        records.update_record(db, document, invoice, row, "qty", value)
        vendors.check_documents(db, TEST_ORG, {document_id})


def shown(values: Sequence[Value]) -> list[tuple[Any, ...]]:
    return [(v.document_type, v.number, v.page, v.line, v.name, v.text) for v in values]


@pytest.mark.usefixtures("vendor_confirmed")
def test_a_quantity_above_the_receipt(queue: Engine) -> None:
    pack = collect(queue, add_case(queue, "D04", ["po", "grn-1", "invoice"]))
    [reason] = pack.reasons
    assert (reason.id, reason.rule, reason.line, reason.difference) == (
        "R1", "QTY_VS_RECEIVED", 1, "20",
    )  # fmt: skip
    assert reason.limits == {"qty_tol": "0"} and "only 100 accepted" in reason.sentence
    number = pack.values[0].number
    assert shown(pack.values) == [
        ("invoice", number, 1, 1, "description", "Ball bearing 6205-2RS"),
        ("invoice", number, 1, 1, "qty", "120"),
        ("purchase_order", "NIS-PO-2318", 1, 1, "qty", "120"),
        ("goods_receipt", "GRN-5119", 1, 1, "received_qty", "100"),
        ("goods_receipt", "GRN-5119", 1, 1, "rejected_qty", "0"),
        ("goods_receipt", "GRN-5119", 1, 1, "accepted_qty", "100"),
    ]
    assert [v.id for v in pack.values] == [f"E{n}" for n in range(1, 7)]
    assert all(v.about == ["R1"] and v.is_certain for v in pack.values)
    [policy] = pack.policies
    assert (policy.id, policy.version, policy.page) == ("P1", 2, 2)
    assert policy.text == "Call [PHONE] or write to [EMAIL]."
    assert pack.missing == [] and not pack.keyword_only


@pytest.mark.usefixtures("vendor_confirmed")
def test_an_earlier_invoice_is_part_of_the_evidence(queue: Engine) -> None:
    pack = collect(queue, add_case(queue, "D13", ["po", "grn-1", "invoice-1", "invoice-2"]))
    billed = [(v.number, v.text) for v in pack.values if v.name == "qty"]
    assert len({number for number, _ in billed}) == 3  # both invoices and the order


@pytest.mark.usefixtures("vendor_confirmed")
@pytest.mark.parametrize(
    ("case", "files", "names", "missing"),
    [
        ("D08", ["po", "invoice"], {"description", "unit_price"}, []),
        ("D15", ["po", "invoice"], {"description", "amount"}, []),
        ("D09", ["po", "grn-1", "invoice"], {"grand_total", "subtotal", "cgst"}, []),
        ("D16", ["po", "grn-1", "invoice"], {"vendor_gstin", "place_of_supply"}, []),
        ("D12", ["po", "invoice"], {"description", "qty"}, ["receipt"]),
        ("D07", ["po", "grn-1", "invoice"], {"document_date"}, ["value"]),
        ("D19", ["invoice"], {"description"}, ["order"]),
        ("D18", ["po", "grn-1", "invoice-1", "invoice-2"], {"document_number"}, []),
        ("D20", ["po", "grn-1", "invoice"], {"vendor_name"}, []),
    ],
)
def test_each_kind_of_reason_gets_what_it_is_about(
    queue: Engine, case: str, files: list[str], names: set[str], missing: list[str]
) -> None:
    pack = collect(queue, add_case(queue, case, files))
    assert names <= {value.name for value in pack.values}
    assert [each.code for each in pack.missing] == missing
    assert all(value.page for value in pack.values)


@pytest.mark.usefixtures("vendor_confirmed")
def test_no_gstin_or_pan_is_ever_in_it(queue: Engine) -> None:
    answer = perfect_answer("D16/invoice")
    gstins = [answer[name]["raw_text"] for name in ("vendor_gstin", "buyer_gstin")]
    text = collect(queue, add_case(queue, "D16", ["po", "grn-1", "invoice"])).model_dump_json()
    assert "[GSTIN]" in text
    for gstin in gstins:
        assert gstin not in text and gstin[2:12] not in text


def test_a_long_document_number_is_not_taken_for_a_phone_number() -> None:
    sentence = "Invoice 9876543210 says so. Call 9876543211."
    assert evidence.masked(sentence, {"9876543210"}) == "Invoice 9876543210 says so. Call [PHONE]."
    gstin = "03ZQACK0000A1Z1"
    assert evidence.masked(f"It is {gstin}.", {gstin}) == "It is [GSTIN]."


# ---- The policies ----


def test_the_question_names_no_value_and_an_unconfirmed_vendor_is_left_out(queue: Engine) -> None:
    find = FakeSearch()
    pack = collect(queue, add_case(queue, "D04", ["po", "grn-1", "invoice"]), find)
    assert [question for question, _, _ in find.asked] == [
        QUESTIONS["QTY_VS_RECEIVED"], QUESTIONS["vendor_unconfirmed"],
    ]  # fmt: skip
    assert {vendor for _, vendor, _ in find.asked} == {None}
    assert [each.code for each in pack.missing] == ["vendor"]
    assert pack.policies[0].about == ["R1", "R2"]  # one section, found twice


@pytest.mark.usefixtures("vendor_confirmed")
def test_the_agreement_of_a_confirmed_vendor_counts(queue: Engine) -> None:
    invoice = add_case(queue, "D04", ["po", "grn-1", "invoice"])
    with Session(queue) as db:
        scope_to_org(db, TEST_ORG)
        vendor_id = db.get_one(Document, invoice).vendor_id
    find = FakeSearch()
    collect(queue, invoice, find)
    assert vendor_id and {vendor for _, vendor, _ in find.asked} == {vendor_id}


def test_the_day_of_the_check_counts_in_indian_time() -> None:
    late = ReconciliationRun(created_at=datetime(2026, 3, 31, 18, 29, tzinfo=UTC))
    later = ReconciliationRun(created_at=datetime(2026, 3, 31, 18, 30, tzinfo=UTC))
    assert evidence.day_of(late) == date(2026, 3, 31)
    assert evidence.day_of(later) == date(2026, 4, 1)  # midnight in India


@pytest.mark.usefixtures("vendor_confirmed")
def test_no_suitable_section_is_named_as_missing(queue: Engine) -> None:
    invoice = add_case(queue, "D04", ["po", "grn-1", "invoice"])
    pack = collect(queue, invoice, FakeSearch(found=False, keyword_only=True))
    assert pack.policies == [] and pack.keyword_only
    assert [each.code for each in pack.missing] == ["policy"]
    assert pack.is_usable  # the values are there


# ---- Changes ----


@pytest.mark.usefixtures("vendor_confirmed")
def test_a_value_that_a_person_changed_says_so(queue: Engine) -> None:
    invoice = add_case(queue, "D04", ["po", "grn-1", "invoice"])
    correct_quantity(queue, invoice, "130")
    check_all(queue)
    pack = collect(queue, invoice)
    [qty] = [v for v in pack.values if v.name == "qty" and v.document_type == "invoice"]
    assert (qty.text, qty.value, qty.changed_by_person) == ("120", "130", True)
    assert not any(v.changed_by_person for v in pack.values if v is not qty)


@pytest.mark.usefixtures("vendor_confirmed")
def test_a_result_is_never_explained_with_other_values_than_its_own(queue: Engine) -> None:
    invoice = add_case(queue, "D04", ["po", "grn-1", "invoice"])
    correct_quantity(queue, invoice, "130")
    with pytest.raises(ResultChanged):
        collect(queue, invoice)  # the new check hasn't run yet


@pytest.mark.usefixtures("vendor_confirmed")
def test_another_invoice_that_arrives_later_changes_nothing(queue: Engine) -> None:
    first = add_case(queue, "D13", ["po", "grn-1", "invoice-1"])
    second = add_case(queue, "D13", ["invoice-2"])
    assert collect(queue, second).reasons
    collect(queue, first)
