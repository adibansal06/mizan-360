"""Values outside the table. Being somewhere on the page is not enough: a subtotal must not pass as
the grand total. Only a misread currency sign, or a small difference in a word, may be forgiven."""

import json
from itertools import permutations
from typing import Any

import pytest

from mizan.extraction.answer import parse_answer
from mizan.extraction.check import CheckedField, check
from mizan.extraction.fields import SPECS
from tests.gold import DEV_FILES, PRACTICE_FILES, gold, pages, perfect_answer
from tests.test_damage import quick_pages

TOTALS = ("subtotal", "tax_total", "grand_total", "cgst", "sgst", "igst")
PRICED = [name for name in DEV_FILES + PRACTICE_FILES if "grn" not in name]
SIGNS = ("", "₹", "₹ ", "† ", "• ", "\ufffd ", "■")  # not misread, and misread in several ways


def bare(raw: str) -> str:
    return raw.replace("₹", "").strip()


def header(name: str, changes: dict[str, dict[str, str]]) -> dict[str, CheckedField]:
    """Only the changed fields. The others are left empty."""
    answer = {**perfect_answer(name), "lines": []}
    for field in SPECS[gold(name)["doc_type"]].header:
        if field not in changes:
            answer[field] |= {"raw_text": "", "evidence": "", "page": 0}
    for field, values in changes.items():
        answer[field] = {**answer[field], **values}
    doc_type = gold(name)["doc_type"]
    return dict(
        check(parse_answer(json.dumps(answer), doc_type), quick_pages(name), doc_type).header
    )


def printed_line(name: str, raw: str) -> str:
    """The label and the amount, as they stand side by side in the page's text."""
    page = pages(name)[-1]
    [*_, line] = [line for line in page.text.splitlines() if raw in line] or [raw]
    return " ".join(line.split())


@pytest.mark.parametrize("name", PRICED)
def test_exchanged_totals_never_pass(name: str) -> None:
    truth: dict[str, Any] = gold(name)
    raws = {f: truth[f]["raw_text"] for f in TOTALS if f in truth and truth[f]["raw_text"]}
    tried = 0
    for field, other in permutations(raws, 2):
        if bare(raws[field]) == bare(raws[other]):
            continue
        own, foreign = printed_line(name, raws[field]), printed_line(name, raws[other])
        if bare(raws[field]) in foreign or bare(raws[other]) in own:
            continue  # both on one line
        for sign in SIGNS:
            for raw, quote in (
                (raws[other], own),  # the other's amount, the field's own quote
                (raws[field], foreign),  # the field's amount, the other's quote
                (raws[other], raws[field]),
                (raws[field], raws[other]),
            ):
                evidence = quote if sign == "" else quote.replace("₹ ", "₹").replace("₹", sign)
                if sign and evidence == quote:
                    evidence = f"{sign}{bare(quote)}"
                checked = header(name, {field: {"raw_text": raw, "evidence": evidence}})[field]
                assert checked.confidence != "verified", (field, other, raw, evidence)
                tried += 1
    assert tried


@pytest.mark.parametrize("name", ["D05/po", "H02/invoice", "H04/po"])
def test_other_differences_are_not_forgiven(name: str) -> None:
    raw = gold(name)["grand_total"]["raw_text"]
    number = bare(raw)
    line = printed_line(name, raw)
    wrong_quotes = [
        line.replace(number, number[:-1] + "9"),  # another digit
        line.replace(number, number.replace(".", "")),
        line.replace("₹", "$"),
        line.replace("₹", "€"),
        line.replace("₹", "-"),
        line.replace("₹ ", "₹").replace("₹", "\u2212"),
        f"Something else {number}",
        f"7 {number}",
    ]
    for quote in wrong_quotes:
        checked = header(name, {"grand_total": {"evidence": quote}})["grand_total"]
        assert checked.confidence != "verified", quote


def test_a_total_with_its_own_wrong_quote_is_a_known_limit() -> None:
    """The subtotal and its own line, given as the grand total: nothing on the page says no. The
    sums will catch this on Day 5 (TOTALS)."""
    raw = gold("H02/invoice")["subtotal"]["raw_text"]
    quote = printed_line("H02/invoice", raw)
    changes = {"grand_total": {"raw_text": raw, "evidence": quote}}
    assert header("H02/invoice", changes)["grand_total"].confidence == "verified"
