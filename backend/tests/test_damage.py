"""Perfect answers, damaged on purpose. A damaged critical value must never pass as verified.

Written before the checks were changed, and counted on the old code first. The numbers in LIMITS
may go down, never up.
"""

import json
from collections import Counter
from collections.abc import Callable, Iterator
from copy import deepcopy
from functools import lru_cache
from itertools import combinations
from typing import Any

import pytest
from generators.cases_practice import PRACTICE_SETS

from mizan.extraction import parse
from mizan.extraction.answer import parse_answer
from mizan.extraction.check import Checked, check
from mizan.extraction.evidence import Page
from mizan.extraction.fields import SPECS, critical_cells
from tests.gold import DEV_FILES, PRACTICE_FILES, gold, page_texts, perfect_answer

GROUPS = {"D01-D20": DEV_FILES, "H01-H04": PRACTICE_FILES}
Row = dict[str, Any]
Answer = dict[str, Any]
Quote = Callable[[Row], None]

# How many damaged critical cells pass, over all three ways of quoting.
# These need the same mistake in every row, or a table with one row, so that no other row shows the
# right column. The old code missed more (D01-D20, H01-H04): every row 2646 and 532, one-row table
# 156 and 69, swapped 48 and 12. The headings of the columns catch the rest now.
LIMITS = {
    "D01-D20": {"wrong column, every row": 18, "swapped, one-row table": 48},
    "H01-H04": {"wrong column, every row": 24, "swapped, one-row table": 12},
}


class QuickPage(Page):
    """Remembers what it looked up, because the same page is checked thousands of times."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._found: dict[tuple[str, str], list[tuple[int, int]]] = {}
        self._has: dict[str, bool] = {}

    def spans(self, quote: str, kind: str = "text") -> list[tuple[int, int]]:
        if (quote, kind) not in self._found:
            self._found[quote, kind] = super().spans(quote, kind)
        return self._found[quote, kind]

    def has(self, quote: str) -> bool:
        if quote not in self._has:
            self._has[quote] = super().has(quote)
        return self._has[quote]


@lru_cache
def quick_pages(name: str) -> tuple[Page, ...]:
    return tuple(QuickPage(page.text, page.words) for page in page_texts(name))


@lru_cache
def _answer(name: str) -> Answer:
    answer = perfect_answer(name)
    for field in SPECS[gold(name)["doc_type"]].header:  # not under test here, and slow
        answer[field] = {"raw_text": "", "page": 0, "evidence": "", "null_reason": "not_present"}
    return answer


def checked_rows(name: str, lines: list[Row]) -> list[dict[str, Checked]]:
    doc_type = gold(name)["doc_type"]
    answer = parse_answer(json.dumps({**_answer(name), "lines": lines}), doc_type)
    return [dict(row.cells) for row in check(answer, quick_pages(name), doc_type).lines]


def _cells(row: Row, leave_out: tuple[str, ...] = ()) -> str:
    skip = ("page", "evidence", "illegible", *leave_out)
    return " ".join(text for name, text in row.items() if text and name not in skip)


def follows(row: Row) -> None:
    """The AI quotes what it read, so the quote has the same mistake."""
    row["evidence"] = _cells(row)


def only_numbers(row: Row) -> None:
    row["evidence"] = _cells(row, ("item_code", "description"))


def stays_true(row: Row) -> None:
    """The quote is right, only the value is wrong."""


QUOTES: tuple[Quote, ...] = (follows, only_numbers, stays_true)


def differs(kind: str, a: str, b: str) -> bool:
    try:
        return parse.to_value(kind, a) != parse.to_value(kind, b)
    except parse.Unreadable:
        return a != b


def other_numbers(name: str, n: int, row: Row) -> dict[str, str]:
    """The numbers in the row that belong to no critical cell, also those we don't ask for."""
    found = {cell: row[cell] for cell in ("discount", "tax_rate", "rejected_qty") if row.get(cell)}
    case, _, file = name.partition("/")
    if file == "invoice":
        for practice in PRACTICE_SETS:
            if practice.id == case:
                typed = practice.rows[n]
                found |= {x: typed[x] for x in ("row_tax", "row_total") if x in typed}
    return {cell: raw.replace("%", "") for cell, raw in found.items()}


def parts(name: str) -> list[list[Row]]:
    """D02 has 34 rows on two pages. It is damaged in groups of eight rows from the same page (the
    columns are compared per page). Every row still gets its turn."""
    lines: list[Row] = _answer(name)["lines"]
    if len(lines) <= 8:
        return [lines]
    pages = [[row for row in lines if row["page"] == n] for n in (1, 2)]
    assert sum(map(len, pages)) == len(lines)
    return [
        page[max(0, min(n, len(page) - 8)) :][:8] for page in pages for n in range(0, len(page), 8)
    ]


def damages(
    name: str, lines: list[Row], quote: Quote
) -> Iterator[tuple[str, list[Row], dict[int, list[str]]]]:
    """(kind of damage, all rows, the damaged cells of each row)"""
    spec = SPECS[gold(name)["doc_type"]]
    critical = sorted(critical_cells(gold(name)["doc_type"], "line"))
    one = "one-row table" if len(lines) == 1 else "one row"

    def with_row(n: int, **cells: str) -> list[Row]:
        changed = deepcopy(lines)
        changed[n].update(cells)
        quote(changed[n])
        return changed

    for n, row in enumerate(lines):
        for cell in critical:
            raw, kind = row[cell], spec.line[cell]
            at = next(k for k, char in enumerate(raw) if char.isdigit())
            digit = str(int(raw[at]) % 9 + 1)
            yield (
                "digit changed",
                with_row(n, **{cell: raw[:at] + digit + raw[at + 1 :]}),
                {n: [cell]},
            )
            yield "not on the page", with_row(n, **{cell: "98765.43"}), {n: [cell]}
            for other in (n - 1, n + 1):
                if 0 <= other < len(lines) and differs(kind, lines[other][cell], raw):
                    taken = lines[other][cell]
                    yield "from another row", with_row(n, **{cell: taken}), {n: [cell]}
            for source, number in other_numbers(name, n, row).items():
                if differs(kind, number, raw):
                    kind_of = f"wrong column, {one}"
                    yield kind_of, with_row(n, **{cell: number}), {n: [cell]}
                    if source in row:  # the AI may also leave the other cell empty
                        yield kind_of, with_row(n, **{cell: number, source: ""}), {n: [cell]}
        a, b = ("qty", "unit_price") if "qty" in critical else ("received_qty", "accepted_qty")
        if differs(spec.line[a], row[a], row[b]):
            yield f"swapped, {one}", with_row(n, **{a: row[b], b: row[a]}), {n: [a, b]}
        yield "row twice", [*lines, deepcopy(row)], {len(lines): critical}
        made_up = {cell: f"{7 + 3 * n + k}1.37" for k, cell in enumerate(critical)}
        new = {**deepcopy(row), **made_up}
        quote(new)
        yield "row that doesn't exist", [*lines, new], {len(lines): critical}
    if len(lines) > 1:
        yield from _every_row(name, quote, lines, critical)


def _every_row(
    name: str, quote: Quote, lines: list[Row], critical: list[str]
) -> Iterator[tuple[str, list[Row], dict[int, list[str]]]]:
    spec = SPECS[gold(name)["doc_type"]]
    for cell in critical:
        for source in other_numbers(name, 0, lines[0]):
            for empty in (False, True) if source in lines[0] else (False,):
                changed, where = deepcopy(lines), {}
                for n, row in enumerate(changed):
                    number = other_numbers(name, n, row).get(source)
                    if number and differs(spec.line[cell], number, row[cell]):
                        row[cell] = number
                        if empty:
                            row[source] = ""
                        quote(row)
                        where[n] = [cell]
                if where:
                    yield "wrong column, every row", changed, where


def missed(files: list[str]) -> tuple[Counter[str], Counter[str], list[str]]:
    tried: Counter[str] = Counter()
    passed: Counter[str] = Counter()
    where = []
    for name in files:
        for quote in QUOTES:
            for kind, lines, damaged in (d for p in parts(name) for d in damages(name, p, quote)):
                rows = checked_rows(name, lines)
                for n, cells in damaged.items():
                    for cell in cells:
                        tried[kind] += 1
                        if not rows[n][cell].needs_check:
                            passed[kind] += 1
                            where.append(f"{kind}: {name} row {n + 1} {cell} ({quote.__name__})")
    return tried, passed, where


@pytest.mark.parametrize("group", GROUPS)
def test_a_damaged_critical_value_never_passes_except_the_known_limits(group: str) -> None:
    tried, passed, where = missed(GROUPS[group])
    assert len(tried) == 10 and min(tried.values()) > 0, tried
    grown = [kind for kind, count in passed.items() if count > LIMITS[group].get(kind, 0)]
    assert not grown, [line for line in where if line.split(":")[0] in grown][:40]


# ---- Two rows that exchange all their numbers ----

# How many of the exchanged critical cells pass. On D01-D20 the first check let 440 of 7840 pass,
# all with a cut description (208 with the item code, 232 without). On H01-H04 none of 3584.
EXCHANGED: dict[str, dict[str, int]] = {"D01-D20": {}, "H01-H04": {}}


def exchanges(name: str) -> Iterator[tuple[str, list[Row], dict[int, list[str]]]]:
    """Every pair of the first six rows. The item code stays or is left out, the description is
    whole or cut to two words, and the quote can also be the other row's true one."""
    spec = SPECS[gold(name)["doc_type"]]
    critical = sorted(critical_cells(gold(name)["doc_type"], "line"))
    numbers = [*critical, "discount", "tax_rate", "rejected_qty"]
    lines = parts(name)[0][:6]
    for pair in combinations(range(len(lines)), 2):
        a, b = pair
        wrong = [x for x in critical if differs(spec.line[x], lines[a][x], lines[b][x])]
        for code in (True, False):
            if code and not lines[a]["item_code"]:
                continue
            for cut in (False, True):
                kind = f"{'item code' if code else 'no item code'}, {'cut' if cut else 'whole'}"
                for quote in (*QUOTES, None):
                    changed = deepcopy(lines)
                    for n, other in ((a, b), (b, a)):
                        row = changed[n]
                        row.update({x: lines[other][x] for x in numbers if x in row})
                        if not code:
                            row["item_code"] = ""
                        if cut:
                            row["description"] = " ".join(row["description"].split()[:2])
                        if quote:
                            quote(row)
                        else:
                            row["evidence"] = lines[other]["evidence"]
                    yield kind, changed, dict.fromkeys(pair, wrong)


def missed_exchanges(files: list[str]) -> tuple[Counter[str], Counter[str], list[str]]:
    tried: Counter[str] = Counter()
    passed: Counter[str] = Counter()
    where = []
    for name in files:
        for kind, lines, damaged in exchanges(name):
            rows = checked_rows(name, lines)
            for n, cells in damaged.items():
                for cell in cells:
                    tried[kind] += 1
                    if not rows[n][cell].needs_check:
                        passed[kind] += 1
                        where.append(f"{kind}: {name} row {n + 1} {cell}")
    return tried, passed, where


@pytest.mark.parametrize("group", GROUPS)
def test_exchanged_rows_never_pass_except_the_known_limits(group: str) -> None:
    tried, passed, where = missed_exchanges(GROUPS[group])
    assert len(tried) == 4 and min(tried.values()) > 0, tried
    grown = [kind for kind, count in passed.items() if count > EXCHANGED[group].get(kind, 0)]
    assert not grown, [line for line in where if line.split(":")[0] in grown][:40]
