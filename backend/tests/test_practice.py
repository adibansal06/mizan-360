"""The practice sets H01 to H07: the typed values agree with each other and with the page, and
nothing else in the dataset changed."""

import hashlib
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from eval import extraction
from generators.practice import build_practice

from mizan.extraction import parse
from mizan.extraction.fields import SPECS
from tests.gold import EXAM_FILES, PRACTICE, PRACTICE_FILES, SUMS_FILES, gold, page_texts
from tests.test_dataset import DATASET

ALL = PRACTICE_FILES + EXAM_FILES + SUMS_FILES
# The documents and answer files of D01-D20 and E01-E50, as they were before the practice sets.
UNCHANGED = "462c086dc3e483a498510f802dad784d62afedbbda819f7aeb317967d35080b7"


def number(field: dict[str, Any]) -> Decimal:
    return Decimal(field["value"] or 0)


def test_the_dataset_is_unchanged() -> None:
    digest = hashlib.sha256((DATASET / "manifest.json").read_bytes()).hexdigest()
    assert digest == UNCHANGED  # it lists the hash of every file; test_dataset.py checks them


def test_the_same_typed_values_give_the_same_files(tmp_path: Path) -> None:
    build_practice(tmp_path)
    files = {p.relative_to(PRACTICE).as_posix() for p in PRACTICE.rglob("*") if p.is_file()}
    files = {name for name in files if not name.startswith("scans/")}  # test_practice_scans.py
    assert files == {p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*") if p.is_file()}
    assert len(files) == 43
    for name in files:
        assert (tmp_path / name).read_bytes() == (PRACTICE / name).read_bytes(), name


@pytest.mark.parametrize("name", [name for name in ALL if "grn" not in name])
def test_the_typed_sums_are_right(name: str) -> None:
    truth = gold(name)
    for row in truth["lines"]:
        amount = number(row["qty"]) * number(row["unit_price"]) - number(row["discount"])
        assert amount == number(row["amount"]) > 0
    assert sum(number(row["amount"]) for row in truth["lines"]) == number(truth["subtotal"])
    taxes = [truth[tax] for tax in ("cgst", "sgst", "igst") if tax in truth]
    tax = sum((number(field) for field in taxes), Decimal(0)) or number(truth["tax_total"])
    assert tax == number(truth["subtotal"]) * 18 / 100
    assert truth["tax_total"]["value"] is None or number(truth["tax_total"]) == tax
    assert number(truth["subtotal"]) + tax == number(truth["grand_total"])


def test_the_typed_sums_of_columns_that_are_not_asked_for() -> None:
    from generators.cases_practice import PRACTICE_SETS

    def plain(raw: str) -> Decimal:
        return Decimal(raw.replace(",", ""))

    seen = 0
    for case in PRACTICE_SETS:
        for row in case.rows:
            if "row_total" in row:
                tax = plain(row["row_tax"]) if "row_tax" in row else 2 * plain(row["half_tax"])
                assert tax == plain(row["amount"]) * 18 / 100
                assert plain(row["amount"]) + tax == plain(row["row_total"])
                seen += 1
    assert seen == 11


@pytest.mark.parametrize("case", ["H01", "H02", "H03", "H04", "H05", "H06", "H07"])
def test_the_three_documents_agree(case: str) -> None:
    order, receipt, invoice = (gold(f"{case}/{name}") for name in ("po", "grn-1", "invoice"))
    for other in (receipt, invoice):
        assert other["po_reference"]["value"] == order["document_number"]["value"]
        assert other["vendor_gstin"]["value"] == order["vendor_gstin"]["value"]
        assert other["document_date"]["value"] > order["document_date"]["value"]
    for ordered, billed in zip(order["lines"], invoice["lines"], strict=True):
        for cell in ("description", "item_code", "qty", "unit", "unit_price", "amount"):
            assert ordered[cell]["value"] == billed[cell]["value"]
    for row in receipt["lines"]:
        assert number(row["received_qty"]) == number(row["accepted_qty"])
        [ordered] = [x for x in order["lines"] if x["description"] == row["description"]]
        assert ordered["qty"]["value"] == row["accepted_qty"]["value"]


@pytest.mark.parametrize("name", ALL)
def test_every_gold_value_is_printed_and_is_our_reading_of_it(name: str) -> None:
    truth = gold(name)
    spec = SPECS[truth["doc_type"]]
    [page] = page_texts(name)
    text = " ".join(page.text.split())
    words = " ".join(str(word[4]) for word in page.words)
    fields = [(kind, truth[field]) for field, kind in spec.header.items()]
    fields += [(kind, row[cell]) for row in truth["lines"] for cell, kind in spec.line.items()]
    for kind, field in fields:
        if raw := field["raw_text"]:
            assert raw in text or raw in words, raw
            assert parse.to_value(kind, raw, parse.numeric_dates(page.text)) == field["value"]


def test_the_exam_is_a_split_of_its_own() -> None:
    ids = {split: [case["id"] for case in extraction.cases_of(split)]
           for split in extraction.PRACTICE_SPLITS}  # fmt: skip
    assert ids == {
        "practice": ["H01", "H02", "H03", "H04"], "practice-exam": ["H05", "H06"],
        "practice-sums": ["H07"],
    }  # fmt: skip
    listed = json.loads((PRACTICE / "manifest.json").read_text("utf-8"))["cases"]
    for case in listed:
        for file in case["files"]:
            path = PRACTICE / case["id"] / file["name"]
            assert hashlib.sha256(path.read_bytes()).hexdigest() == file["sha256"]
    assert not {case["id"] for split in ("dev", "eval") for case in extraction.cases_of(split)} & {
        case["id"] for case in listed
    }
