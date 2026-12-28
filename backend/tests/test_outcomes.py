"""The outcome scorer on D01 to D20, with the gold values: made-up perfect readings, so this scores
the matching and says nothing about how well an AI reads."""

from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest
from eval.extraction import cases_of
from eval.outcomes import Found, differences
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from mizan import records
from mizan.db import scope_to_org
from mizan.models import Invoice
from mizan.reconciliation import runs
from tests.conftest import TEST_ORG
from tests.reading import add_read, check_all
from tests.test_runs import latest, org, vendor_confirmed  # noqa: F401 - fixtures

STEPS = [
    pytest.param(case["id"], step, id=f"{case['id']}-{step['step']}")
    for case in cases_of("dev")
    for step in case["steps"]
    if step["marked_as"] == "not_marked"  # D19-2: marking goods or a service doesn't exist yet
]


def found(engine: Engine, documents: dict[str, UUID], invoice: str) -> Found:
    files = {str(document): name for name, document in documents.items()}
    run = latest(engine, documents[invoice])
    with Session(engine) as db:
        scope_to_org(db, TEST_ORG)
        read = db.scalars(select(Invoice.run_id).where(Invoice.id == run.invoice_id)).one()
        header = records.values_of(db, read).header.values()
        return Found(
            run.outcome,
            [(r.outcome, r.rule_id, r.code, r.line, r.difference)
             for r in runs.reasons_of(db, run.id)],
            # The order's line is its position; every dev order prints 1, 2, 3...
            [(x.line, x.po_line, x.mode, x.outcome, [files[r["document_id"]] for r in x.receipts])
             for x in runs.lines_of(db, run.id)],
            [each.problem for each in header if each.needs_check and each.problem],
        )  # fmt: skip


def test_all_twenty_are_scored() -> None:
    assert {case for case, _ in (step.values for step in STEPS)} == {
        f"D{n:02}" for n in range(1, 21)
    }
    assert len(STEPS) == 23


@pytest.mark.usefixtures("org", "vendor_confirmed")
@pytest.mark.parametrize(("case", "step"), STEPS)
def test_dev_sets_give_the_expected_outcome_reasons_flags_and_lines(
    queue: Engine, case: str, step: dict[str, Any]
) -> None:
    documents = {}
    for name in step["documents"]:
        documents[name] = add_read(queue, f"{case}/{name.removesuffix('.pdf')}", TEST_ORG)
    check_all(queue)
    assert differences(found(queue, documents, step["invoice"]), step["gold"]) == []


LABEL: dict[str, Any] = {
    "outcome": "NEEDS_REVIEW",
    "reasons": [{"outcome": "NEEDS_REVIEW", "rule": "GST_HEAD", "code": None, "line": None,
                 "difference": None}],
    "flags": ["wrong_tax_head"],
    "lines": [],
}  # fmt: skip
RIGHT = ("NEEDS_REVIEW", "GST_HEAD", "wrong_tax_head", None, None)


@pytest.mark.parametrize(
    ("reasons", "problems", "wrong"),
    [
        ([RIGHT], (), []),
        ([], (), ["reasons", "flags"]),  # the right outcome alone isn't enough
        ([("NEEDS_REVIEW", "GST_RATE", None, None, None)], (), ["reasons", "flags"]),
        ([RIGHT, ("NEEDS_REVIEW", "UNIT", None, 1, None)], (), ["reasons"]),
        ([(*RIGHT[:4], Decimal(1))], (), ["reasons"]),
        ([RIGHT], ("ambiguous_date",), ["flags"]),
        ([RIGHT], ("not_present",), []),  # a problem, but no label of the dataset
    ],
)
def test_the_scorer_sees_every_difference(
    reasons: list[Any], problems: tuple[str, ...], wrong: list[str]
) -> None:
    said = differences(Found("NEEDS_REVIEW", reasons, [], problems), LABEL)
    assert [each.split(":")[0] for each in said] == wrong
