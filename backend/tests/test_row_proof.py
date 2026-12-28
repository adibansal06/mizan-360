"""What proves a table row, and when a description is whole. The pages are small tables drawn as
words with positions, or the dev and practice documents."""

import json
from collections import Counter
from collections.abc import Callable
from typing import Any

import pytest

from mizan.extraction.answer import parse_answer
from mizan.extraction.check import Reading, check
from mizan.extraction.evidence import Page, RowQuote, row_problems, value_problem
from mizan.extraction.fields import SPECS
from tests.gold import DEV_FILES, PRACTICE_FILES, gold, perfect_answer
from tests.test_damage import GROUPS, Row, checked_rows, damages, follows, parts, quick_pages

ALL = DEV_FILES + PRACTICE_FILES
KINDS = SPECS["invoice"].line
NUMBERS = frozenset({"qty", "unit_price", "amount"})


def table(*lines: tuple[float, dict[float, str]]) -> Page:
    """(y, {x: text}) for each printed line. A letter is 0.01 wide, a line 0.01 high."""
    words = []
    for y, cells in lines:
        for x, text in cells.items():
            for word in text.split(" "):
                words.append((x, y, x + 0.01 * len(word), y + 0.01, word))
                x += 0.01 * len(word) + 0.005
    return Page(" ".join(str(word[4]) for word in words), words)


def row(description: str, qty: str, price: str, amount: str, quote: str = "", **more: str) -> Any:
    cells = {"description": description, "qty": qty, "unit_price": price, "amount": amount, **more}
    return RowQuote(cells, quote or " ".join(cells.values()))


BOLTS = table(
    (0.10, {0.1: "Bolt M12 x 80", 0.5: "10", 0.6: "5.00", 0.8: "50.00"}),
    (0.12, {0.1: "Lot 77"}),
    (0.14, {0.1: "Bolt M12", 0.5: "20", 0.6: "3.00", 0.8: "60.00"}),
    (0.16, {0.1: "Lot 78"}),
    (0.20, {0.6: "Total", 0.8: "110.00"}),
)


def problems(page: Page, *rows: Any) -> list[dict[str, str | None]]:
    return row_problems(page, rows, KINDS, NUMBERS)


def test_a_note_added_to_the_description_does_not_flag_the_numbers() -> None:
    found = problems(
        BOLTS,
        row("Bolt M12 x 80 Lot 77", "10", "5.00", "50.00"),
        row("Bolt M12 Lot 78", "20", "3.00", "60.00"),
    )
    for cells in found:
        assert cells["description"] == "evidence_not_found"
        assert {cells[name] for name in NUMBERS} == {None}


def test_a_shorter_description_in_another_row_proves_nothing() -> None:
    quote = "Bolt M12 20 3.00 60.00"
    [first] = problems(BOLTS, row("Bolt M12 x 80 Lot 77", "20", "3.00", "60.00", quote))
    assert {first[name] for name in NUMBERS} == {"wrong_row"}


@pytest.mark.parametrize(
    "quote",
    [
        "Bolt M12 20 3.00 60.00 50.00",  # another row's amount
        "Bolt M12 20 3.00 60.00 61.00",  # a number that isn't printed
        "Bolt M12 20 3.00 -60.00",
        "Bolt M12 20 $3.00 60.00",
        "Bolt M12 20 3.00",  # the amount isn't quoted
        "Bolt M12 20 3.00 6O.00",
        "Bolt M12 x 80 20 3.00 60.00",
        "Bolt M12 20 3.00 60.00Mystery",  # both parts must be printed
    ],
)
def test_a_quote_with_other_digits_or_another_row_is_still_flagged(quote: str) -> None:
    [found] = problems(BOLTS, row("Bolt M12", "20", "3.00", "60.00", quote))
    assert {found[name] for name in NUMBERS} == {"evidence_not_found"}


@pytest.mark.parametrize(
    "quote",
    [
        "Bolt M12 20 † 3.00 †60.00",
        "Bolt M12 20 ₹3.00 ₹ 60.00",
        "Bolt M12 Lot 78 20 3.00 60.00",
        "Bott M12 20 3.00 60.00 zzz",  # misread words
        "M12 20 3.00 60.00Bolt",
    ],
)
def test_a_misread_sign_or_word_in_the_quote_flags_nothing(quote: str) -> None:
    [found] = problems(BOLTS, row("Bolt M12", "20", "3.00", "60.00", quote))
    assert set(found.values()) == {None}


def test_a_description_that_fits_several_rows_proves_nothing() -> None:
    """Bolt M12 with the numbers of Bolt M12 x 80. The words do stand beside those numbers."""
    [found] = problems(BOLTS, row("Bolt M12", "10", "5.00", "50.00"))
    assert {found[name] for name in NUMBERS} == {"wrong_row"}
    [right] = problems(BOLTS, row("Bolt M12", "20", "3.00", "60.00"))  # the whole cell
    assert set(right.values()) == {None}
    [only] = problems(BOLTS, row("Bolt M12 x", "10", "5.00", "50.00"))  # cut, but fits one row
    assert only.pop("description") == "may_be_incomplete" and set(only.values()) == {None}


def test_a_note_added_to_a_description_that_two_rows_have_proves_nothing() -> None:
    page = table(
        (0.10, {0.1: "Hex bolt", 0.5: "10", 0.6: "5.00", 0.8: "50.00"}),
        (0.12, {0.1: "Lot 77"}),
        (0.14, {0.1: "Hex bolt", 0.5: "20", 0.6: "3.00", 0.8: "60.00"}),
        (0.16, {0.1: "Lot 78"}),
    )
    quote = "Hex bolt 20 3.00 60.00"
    [found] = problems(page, row("Hex bolt Lot 77", "20", "3.00", "60.00", quote))
    assert {found[name] for name in NUMBERS} == {"wrong_row"}


def test_an_item_code_beside_other_numbers() -> None:
    page = table(
        (0.10, {0.1: "Hex bolt long", 0.3: "HB-1", 0.5: "10", 0.6: "5.00", 0.8: "50.00"}),
        (0.14, {0.1: "Hex bolt short", 0.3: "HB-2", 0.5: "20", 0.6: "3.00", 0.8: "60.00"}),
    )
    for description in ("Hex bolt long", "Hex bolt short", "Hex bolt"):
        [found] = problems(page, row(description, "20", "3.00", "60.00", item_code="HB-1"))
        assert {found[name] for name in NUMBERS} == {"wrong_row"}, description
    for description in ("Hex bolt short", "Hex bolt"):  # its own code proves the row
        [right] = problems(page, row(description, "20", "3.00", "60.00", item_code="HB-2"))
        assert {right[name] for name in NUMBERS} == {None}, description


def test_an_item_code_under_the_description_belongs_to_the_row() -> None:
    page = table(
        (0.10, {0.1: "Hex bolt", 0.5: "10", 0.6: "5.00", 0.8: "50.00"}),
        (0.112, {0.1: "long type"}),
        (0.124, {0.1: "HB-1"}),
    )
    whole = row("Hex bolt long type", "10", "5.00", "50.00", item_code="HB-1")
    assert set(problems(page, whole)[0].values()) == {None}
    both = row("Hex bolt long type HB-1", "10", "5.00", "50.00", item_code="HB-1")
    [found] = problems(page, both)
    assert found.pop("description") == "holds_another_cell"
    assert set(found.values()) == {None}


def test_a_wrapped_description_printed_after_the_numbers() -> None:
    """These pages are printed line by line, so the second line follows the amount."""
    page = table(
        (0.10, {0.1: "Hex bolt", 0.5: "10", 0.6: "5.00", 0.8: "50.00"}),
        (0.112, {0.1: "long type"}),
        (0.14, {0.1: "Hex bolt", 0.5: "20", 0.6: "3.00", 0.8: "60.00"}),
        (0.152, {0.1: "short type"}),
    )
    right = [
        row("Hex bolt long type", "10", "5.00", "50.00"),
        row("Hex bolt short type", "20", "3.00", "60.00"),
    ]
    assert [set(cells.values()) for cells in problems(page, *right)] == [{None}] * 2
    [cut] = problems(page, row("Hex bolt long", "10", "5.00", "50.00"))
    assert cut.pop("description") == "may_be_incomplete" and set(cut.values()) == {None}
    [both] = problems(page, row("Hex bolt", "10", "5.00", "50.00"))  # fits two rows
    assert {both[name] for name in NUMBERS} == {"wrong_row"}
    [other] = problems(page, row("Hex bolt long type", "20", "3.00", "60.00"))
    assert {other[name] for name in NUMBERS} == {"wrong_row"}


def test_rows_close_together_stay_apart() -> None:
    page = table(
        (0.100, {0.1: "Hex bolt", 0.5: "10", 0.6: "5.00", 0.8: "50.00"}),
        (0.112, {0.1: "Hex nut", 0.5: "20", 0.6: "3.00", 0.8: "60.00"}),
        (0.124, {0.1: "Washer", 0.5: "30", 0.6: "1.00", 0.8: "30.00"}),
    )
    found = problems(
        page,
        row("Hex bolt", "10", "5.00", "50.00"),
        row("Hex nut", "20", "3.00", "60.00"),
        row("Washer", "30", "1.00", "30.00"),
    )
    assert [set(cells.values()) for cells in found] == [{None}] * 3


@pytest.mark.parametrize(
    ("heading", "is_other"),
    [
        ("Discount", True), ("Less discount", True), ("Disc. %", True), ("GST Rate", True),
        ("Tax (₹)", True), ("%", True), ("Rejected Qty", True), ("Rate", False),
        ("Taxable", False), ("Amount less discount", False), ("Rate excl. GST", False),
        ("Net of tax", False), ("Total incl. GST", False),
    ],
)  # fmt: skip
def test_a_number_under_the_heading_of_another_column(heading: str, is_other: bool) -> None:
    page = table(
        (0.10, {0.1: "Item", 0.5: "Qty", 0.6: heading, 0.85: "Amount"}),
        (0.14, {0.1: "Hex bolt", 0.5: "10", 0.6: "5.00", 0.85: "50.00"}),
    )
    [found] = problems(page, row("Hex bolt", "10", "5.00", "50.00"))
    assert found.pop("unit_price") == ("wrong_column" if is_other else None)
    assert set(found.values()) == {None}


# ---- Descriptions of the dev and practice documents ----


def read(name: str, change: Callable[[Row], None]) -> list[dict[str, Any]]:
    changed = [dict(row) for row in perfect_answer(name)["lines"]]
    for one in changed:
        change(one)
        follows(one)
    return checked_rows(name, changed)


CUTS: dict[str, Callable[[list[str]], list[str]]] = {
    "the second half": lambda words: words[: len(words) // 2],
    "the last word": lambda words: words[:-1],
    "the first word": lambda words: words[1:],
}


@pytest.mark.parametrize("cut", CUTS)
def test_a_description_that_is_cut_short_is_never_verified(cut: str) -> None:
    tried = 0
    for name in ALL:

        def shorten(one: Row) -> None:
            one["description"] = " ".join(CUTS[cut](one["description"].split()))

        for cells in read(name, shorten):
            if cells["description"].raw_text:
                assert cells["description"].confidence != "verified", (name, cells["description"])
                assert not cells["description"].needs_check
                tried += 1
    assert tried > 200


def test_how_many_right_descriptions_may_be_incomplete() -> None:
    """A note right under a description can look like the rest of it. Harmless, but a needless
    message: the owner's limit is about 1 in 10."""
    found = Counter(
        cells["description"].problem for name in ALL for cells in read(name, lambda _: None)
    )
    assert found[None] == found.total(), found


@pytest.mark.parametrize("group", GROUPS)
def test_a_badly_quoted_row_hides_no_damage(group: str) -> None:
    """Misread signs and words are forgiven in a quote. A wrong value beside them isn't."""

    def badly(one: Row) -> None:
        follows(one)
        one["evidence"] = "zzz † " + one["evidence"].replace("₹", "•") + " †"

    for name in GROUPS[group]:
        for part in parts(name)[:1]:
            for kind, lines, damaged in damages(name, part, badly):
                if "every row" in kind or "one-row table" in kind:
                    continue  # known limits
                rows = checked_rows(name, lines)
                for n, cells in damaged.items():
                    assert all(rows[n][cell].needs_check for cell in cells), (kind, name, n)


# ---- Outside the table ----


def test_a_misread_rupee_sign_beside_a_total() -> None:
    page = table((0.1, {0.1: "Consignment value ₹ 17,200.00"}), (0.2, {0.1: "GST ₹3,096.00"}))
    for quote in (
        "Consignment value † 17,200.00",
        "Consignment value •17,200.00",
        "Consignmemt value ₹17,200.00",
    ):
        assert value_problem(page, "17,200.00", "money", quote) is None, quote
        assert value_problem(page, "₹ 17,200.00", "money", quote) is None, quote
    for quote in (
        "GST † 17,200.00",
        "Consignment value zzz † 17,200.00",
        "Consignment value $ 17,200.00",
        "Consignment value † 17,200",
        "GST † 3,096.00",
    ):
        assert value_problem(page, "17,200.00", "money", quote), quote


def test_the_message_never_holds_up_a_document() -> None:
    name = "H01/invoice"
    answer = perfect_answer(name)
    for one in answer["lines"]:
        one["description"] = one["description"].split()[0]
    reading: Reading = check(
        parse_answer(json.dumps(answer), "invoice"), quick_pages(name), gold(name)["doc_type"]
    )
    assert {r.cells["description"].problem for r in reading.lines} == {"may_be_incomplete"}
    assert not reading.needs_review
