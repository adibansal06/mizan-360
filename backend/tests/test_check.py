"""Checking an AI answer against the page. The dev set shows that good answers pass; the rest
shows that wrong ones don't."""

import json
import time
from typing import Any

import pytest

from mizan.extraction.answer import BadAnswer, parse_answer, schema
from mizan.extraction.check import Reading, check
from mizan.extraction.evidence import Page, value_problem
from mizan.extraction.fields import SPECS
from tests.gold import DEV_FILES, gold, pages, perfect_answer

D04, D11 = "D04/invoice", "D11/invoice"


def read(answer: dict[str, Any], on: list[Page], doc_type: str = "invoice") -> Reading:
    return check(parse_answer(json.dumps(answer), doc_type), on, doc_type)


@pytest.mark.parametrize("name", DEV_FILES)
def test_a_perfect_answer_gives_the_gold_values(name: str) -> None:
    truth = gold(name)
    reading = read(perfect_answer(name), pages(name), truth["doc_type"])
    for field, checked in reading.header.items():
        assert checked.value == truth[field]["value"], field
        if checked.raw_text and checked.problem != "ambiguous_date":
            assert checked.confidence == "verified", (field, checked.problem)
    for row, true_row in zip(reading.lines, truth["lines"], strict=True):
        for cell, checked_cell in row.cells.items():
            assert checked_cell.value == true_row[cell]["value"], cell
            if checked_cell.raw_text:
                assert checked_cell.confidence == "verified", (cell, checked_cell.problem)
    for row in reading.charges:
        assert {cell.confidence for cell in row.cells.values()} == {"verified"}
    # D07: an ambiguous date. D19: no PO number.
    assert reading.needs_review == (name in ("D07/invoice", "D19/invoice"))


def changed(name: str, **header: str) -> Reading:
    answer = perfect_answer(name)
    for field, raw in header.items():
        answer[field] |= {"raw_text": raw, "evidence": raw, "page": 1, "null_reason": "none"}
    return read(answer, pages(name))


def test_a_value_that_is_not_on_the_page() -> None:
    field = changed(D04, grand_total="₹56,818.00").header["grand_total"]
    assert (field.confidence, field.problem) == ("plausible", "evidence_not_found")
    assert field.needs_check


@pytest.mark.parametrize("raw", ["UB-7725", "7724", "UB-772"])
def test_digits_must_match_exactly_and_as_a_whole(raw: str) -> None:
    assert changed(D04, document_number=raw).header["document_number"].needs_check


def test_words_may_differ_a_little_but_digits_may_not() -> None:
    reading = changed(D04, vendor_name="Udaharan Bearing Pvt Ltd")
    assert reading.header["vendor_name"].confidence == "verified"
    assert changed(D04, vendor_name="Example Bearings").header["vendor_name"].problem


def test_evidence_must_be_on_its_page_and_contain_the_value() -> None:
    answer = perfect_answer(D04)
    answer["document_number"]["evidence"] = "INVOICE DATE"
    answer["po_reference"]["evidence"] = "Your order NIS-PO-2318"
    answer["vendor_gstin"]["page"] = 2
    header = read(answer, pages(D04)).header
    assert header["document_number"].problem == "evidence_not_found"
    assert header["po_reference"].problem == "evidence_not_found"
    assert header["vendor_gstin"].problem == "no_such_page"


def test_evidence_may_include_its_label_in_reading_order() -> None:
    answer = perfect_answer(D11)
    answer["document_number"]["evidence"] = "Bill No. : KPL-3318"
    assert read(answer, pages(D11)).header["document_number"].confidence == "verified"


def rows(name: str, change: Any) -> list[dict[str, str | None]]:
    answer = perfect_answer(name)
    change(answer["lines"])
    reading = read(answer, pages(name))
    return [{cell: c.problem for cell, c in row.cells.items() if c.needs_check}
            for row in reading.lines]  # fmt: skip


def requote(row: dict[str, Any]) -> None:
    cells = [row[cell] for cell in SPECS["invoice"].line]
    row["evidence"] = " ".join(cell for cell in cells if cell)


@pytest.mark.parametrize("name", [D04, D11])
def test_a_number_from_another_row(name: str) -> None:
    def swap(lines: Any) -> None:
        lines[0]["qty"] = lines[1]["qty"]
        requote(lines[0])

    first, second = rows(name, swap)
    assert first["qty"] == "wrong_row"
    assert second == {}


@pytest.mark.parametrize("name", [D04, D11])
def test_all_numbers_from_another_row(name: str) -> None:
    def swap(lines: Any) -> None:
        for cell in ("qty", "unit_price", "amount"):
            lines[0][cell], lines[1][cell] = lines[1][cell], lines[0][cell]
        requote(lines[0])
        requote(lines[1])

    assert all(len(row) == 3 for row in rows(name, swap))


def test_quantity_and_price_swapped_in_one_row() -> None:
    def swap(lines: Any) -> None:
        lines[1]["qty"], lines[1]["unit_price"] = lines[1]["unit_price"], lines[1]["qty"]

    found = rows("D02/invoice", swap)
    assert found[1] == {"qty": "wrong_column", "unit_price": "wrong_column"}
    assert [n for n, row in enumerate(found) if row] == [1]


def test_one_printed_number_cannot_be_two_cells() -> None:
    def copy(lines: Any) -> None:
        lines[0]["qty"] = lines[0]["amount"]

    assert "wrong_row" in rows(D04, copy)[0].values()


def test_the_same_row_twice() -> None:
    def twice(lines: Any) -> None:
        lines[1].update(lines[0])

    first, second = rows(D04, twice)
    assert first == {}
    assert len(second) == 3


def test_evidence_of_another_row() -> None:
    def swap(lines: Any) -> None:
        lines[0]["evidence"] += " " + lines[1]["evidence"]

    first, second = rows(D11, swap)
    assert set(first.values()) == {"evidence_not_found"} and len(first) == 3
    assert second == {}


def test_a_row_that_is_not_there() -> None:
    def add(lines: Any) -> None:
        lines.append({**lines[0], "qty": "7", "unit_price": "11.00", "amount": "77.00"})

    assert len(rows(D04, add)[2]) == 3


def test_a_page_without_text_can_never_be_verified() -> None:
    [page] = pages(D04)
    blank = Page("", [], readable=False)
    answer = perfect_answer(D04)
    assert not read(answer, [page]).needs_review
    reading = read(answer, [page, blank])
    assert reading.unreadable_pages == [2] and reading.needs_review
    answer["grand_total"]["page"] = answer["lines"][0]["page"] = 2
    reading = read(answer, [page, blank])
    assert reading.header["grand_total"].problem == "page_unreadable"
    assert reading.lines[0].cells["qty"].problem == "page_unreadable"


def test_missing_critical_values_are_flagged() -> None:
    answer = perfect_answer(D04)
    answer["grand_total"] = {
        "raw_text": "", "page": 0, "evidence": "", "null_reason": "illegible",
    }  # fmt: skip
    answer["lines"][0]["amount"] = ""
    answer["lines"][0]["illegible"] = ["amount"]
    reading = read(answer, pages(D04))
    assert reading.header["grand_total"].problem == "illegible"
    assert reading.lines[0].cells["amount"].problem == "illegible"
    assert (
        reading.header["grand_total"].needs_check and reading.lines[0].cells["amount"].needs_check
    )
    answer["lines"] = []
    assert read(answer, pages(D04)).needs_review


def test_taxes_stand_in_for_a_total_that_is_not_printed() -> None:
    answer = perfect_answer(D04)
    assert answer["tax_total"]["raw_text"] == ""
    assert not read(answer, pages(D04)).needs_review
    answer["igst"] |= {"raw_text": "₹8,668.00", "evidence": "₹8,668.00"}
    assert read(answer, pages(D04)).header["igst"].needs_check
    answer["igst"] |= {"raw_text": "", "null_reason": "not_present"}
    assert read(answer, pages(D04)).header["tax_total"].needs_check


def test_a_page_with_very_many_words_is_checked_quickly() -> None:
    words = [(0.1, 0.1, 0.2, 0.2, f"word{n % 7}x") for n in range(100_000)]
    crowded = Page(" ".join(str(word[4]) for word in words), words)
    started = time.monotonic()
    assert all(value_problem(crowded, f"nothing {n}", "text", "nothing") for n in range(50))
    assert time.monotonic() - started < 10


# ---- The shape of the answer ----


def problems(answer: object) -> list[str]:
    with pytest.raises(BadAnswer) as error:
        parse_answer(answer if isinstance(answer, str) else json.dumps(answer), "invoice")
    return error.value.problems


def test_an_answer_of_the_wrong_shape_is_refused_whole() -> None:
    good = perfect_answer(D04)
    assert problems("{") == ["answer: json_invalid"]
    assert problems({k: v for k, v in good.items() if k != "subtotal"}) == ["subtotal: missing"]
    assert problems({**good, "note": "x"}) == ["note: extra_forbidden"]
    number = json.loads(json.dumps(good))
    number["lines"][0]["amount"] = 29400.0
    assert problems(number) == ["lines.0.amount: string_type"]
    for bad in ("a\x00b", "\ud800"):
        assert problems({**good, "vendor_name": {**good["vendor_name"], "raw_text": bad}})


def test_problems_never_quote_the_answer() -> None:
    assert "56,817" not in str(problems({**perfect_answer(D04), "lines": "56,817"}))


def test_the_schema_keeps_to_what_the_provider_supports() -> None:
    allowed = {"type", "properties", "required", "additionalProperties", "items", "enum", "$ref",
               "$defs"}  # fmt: skip

    def walk(node: dict[str, Any]) -> None:
        assert set(node) <= allowed
        if node.get("type") == "object":
            assert node["additionalProperties"] is False
            assert node["required"] == list(node["properties"])
        for child in [*node.get("properties", {}).values(), *node.get("$defs", {}).values()]:
            walk(child)
        if "items" in node:
            walk(node["items"])

    for doc_type in SPECS:
        walk(schema(doc_type))
