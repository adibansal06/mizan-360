"""Each fixed question to the policies, asked with stored embeddings: no call to Google.

A new or changed question has no stored embedding yet. From the repo root:
uv run --project backend python -m eval run --suite investigation --embed-questions
"""

from collections.abc import Iterator
from datetime import date
from uuid import UUID, uuid4

import pytest
from eval import retrieval
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from mizan.embeddings import ReplayEmbeddings
from mizan.investigation.evidence import SECTIONS_PER_QUESTION
from mizan.investigation.questions import QUESTIONS, topic_of
from mizan.reconciliation import engine as rules
from mizan.search import Found, ranked

# Which section of the matching policy explains the rule. Written by hand.
EXPLAINS = {
    "PRICE_VARIANCE": "4. Price",
    "QTY_VS_RECEIVED": "5. Quantity and partial deliveries",
    "QTY_VS_ORDERED": "5. Quantity and partial deliveries",
    "LINE_ARITHMETIC": "6. Line amounts and totals",
    "TOTALS": "6. Line amounts and totals",
    "EXTRA_CHARGE": "7. Extra charges",
    "GST_RATE": "8. GST, currency and units",
    "GST_HEAD": "8. GST, currency and units",
    "GSTIN_VALID": "8. GST, currency and units",
    "CURRENCY": "8. GST, currency and units",
    "UNIT": "8. GST, currency and units",
    "VENDOR_CONSISTENCY": "3. Unclear values and unconfirmed vendors",
    "DUPLICATE_HARD": "10. Duplicate invoices",
    "DUPLICATE_SOFT": "10. Duplicate invoices",
    "TRUST_GATE": "3. Unclear values and unconfirmed vendors",
    "value_needed": "3. Unclear values and unconfirmed vendors",
    "awaiting_receipt": "2. How an invoice is matched",
    "awaiting_classification": "9. Invoices without a purchase order",
    "vendor_unconfirmed": "3. Unclear values and unconfirmed vendors",
    "goods_or_service_unknown": "2. How an invoice is matched",
    "earlier_invoice_unclear": "5. Quantity and partial deliveries",
    "receipt_unclear": "5. Quantity and partial deliveries",
}
# The policies say nothing about these, so the explanation names it as missing.
NOT_IN_THE_POLICIES = {
    "BUYER", "several_orders", "line_unpaired", "line_ambiguous", "line_conflict", "line_split",
    "quantity_not_positive", "no_lines", "checks_not_built",
}  # fmt: skip
CHECKED_ON = date(2026, 12, 29)


@pytest.fixture(scope="module")
def questions() -> dict[str, str]:
    return {topic: question for topic, question in QUESTIONS.items() if question}


@pytest.fixture
def client(queue: Engine) -> Iterator[retrieval.Client]:
    with Session(queue) as db:
        yield retrieval.prepare(db, ReplayEmbeddings(retrieval.ANSWERS))


def ask(client: retrieval.Client, question: str, vendor: UUID | None) -> list[Found]:
    provider = ReplayEmbeddings(retrieval.ANSWERS)
    [(_, vector)] = retrieval.embedded([{"question": question}], provider)
    return ranked(
        client.db, client.org_id, question, vector, vendor_id=vendor, on=CHECKED_ON
    )[:SECTIONS_PER_QUESTION]  # fmt: skip


def test_every_rule_and_code_is_listed(questions: dict[str, str]) -> None:
    assert set(questions) == set(EXPLAINS)
    assert set(QUESTIONS) - set(questions) == NOT_IN_THE_POLICIES
    assert set(rules._IN_WORDS) <= set(QUESTIONS)
    assert topic_of("TRUST_GATE", None) == "TRUST_GATE"
    assert topic_of("CURRENCY", "value_needed") == "value_needed"
    assert topic_of("GST_HEAD", "wrong_tax_head") == "GST_HEAD"
    assert topic_of(None, "something_new") is None


def test_every_question_finds_the_section_that_explains_its_rule(
    client: retrieval.Client, questions: dict[str, str]
) -> None:
    wrong = {}
    for topic, question in questions.items():
        for vendor in (None, uuid4(), client.vendor_id):  # none, one without documents, V04
            found = ask(client, question, vendor)
            right = [s for s in found if s.heading == EXPLAINS[topic] and "Matching" in s.title]
            if not right or right[0].version != 2:
                wrong[topic, vendor == client.vendor_id] = [s.heading for s in found]
    assert wrong == {}
