"""Finds what the AI quoted on the page itself, among the words PyMuPDF read.

Spaces and upper or lower case don't matter. Words may differ a little. Digits must be the same.
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import cached_property
from typing import Any

from mizan.extraction.fields import NUMERIC

ALIKE = 0.9  # how close two words must be
MAX_QUOTE = 600  # characters; anything longer isn't a quote
MAX_FUZZY_WORDS = 5000  # on one page. Beyond this only exact matches count, to stay fast


@dataclass(frozen=True)
class Box:
    """Where something is printed, as parts of the page's width and height."""

    x0: float
    y0: float
    x1: float
    y1: float

    def beside(self, other: "Box") -> bool:
        """On the same printed line. A cell that wraps counts for every line it covers."""
        shared = min(self.y1, other.y1) - max(self.y0, other.y0)
        return shared >= 0.5 * min(self.y1 - self.y0, other.y1 - other.y0)

    def under(self, other: "Box") -> bool:
        """In the same column."""
        return min(self.x1, other.x1) > max(self.x0, other.x0)

    def around(self, other: "Box") -> "Box":
        return Box(
            min(self.x0, other.x0),
            min(self.y0, other.y0),
            max(self.x1, other.x1),
            max(self.y1, other.y1),
        )


def _pattern(quote: str, kind: str) -> re.Pattern[str]:
    """`quote` as whole words: 6205 isn't found in BR-6205-2RS, nor 12 in 112 or in 1 2."""
    text = " ".join(quote.split())
    parts: list[str] = []
    for i, char in enumerate(text):
        if char == " ":
            continue
        if parts:
            spaced = text[i - 1] == " "
            before = text[i - 2] if spaced else text[i - 1]
            inside_number = before in "0123456789.," and char in "0123456789.,"
            parts.append((" " if spaced else "") if inside_number else " ?")
        parts.append(re.escape(char))
    start = r"(?<![^\W_])(?<![0-9][.,])(?<![^\W_][-/])"
    end = r"(?![^\W_])(?![.,][0-9])(?![-/][^\W_])"
    if kind in NUMERIC - {"rate"}:  # a minus sign, or brackets that mean one, can't be left out
        start += r"(?<![-\u2212(])(?<!\(-\) )"
        end += r"(?!-)"
    return re.compile(start + "".join(parts) + end, re.IGNORECASE)


def contains(text: str, quote: str, kind: str = "text") -> bool:
    return bool(quote.strip()) and bool(_pattern(quote, kind).search(" ".join(text.split())))


def _tokens(text: str) -> list[str]:
    stripped = (token.strip(".,:;|()[]*'\"").casefold() for token in text.split())
    return [token for token in stripped if token]


def _same_word(a: str, b: str) -> bool:
    if a == b:
        return True
    if any(c.isdigit() for c in a + b):
        return False
    return SequenceMatcher(None, a, b, autojunk=False).ratio() >= ALIKE


def _nearly_in(quote: Sequence[str], words: Sequence[str]) -> int | None:
    """Where the quote starts in the words, allowing for small differences in words only."""
    if len(words) > MAX_FUZZY_WORDS:
        return None
    for start in range(len(words) - len(quote) + 1):
        if all(_same_word(token, words[start + n]) for n, token in enumerate(quote)):
            return start
    return None


class Page:
    """`words` as in mizan.pdf.PageText: x0, y0, x1, y1, word."""

    def __init__(self, text: str, words: Sequence[Sequence[Any]], *, readable: bool = True) -> None:
        self.text = text
        self.readable = readable
        self._sorted = " ".join(text.split())
        self._boxes = [Box(*(float(n) for n in word[:4])) for word in words]
        self._words = [str(word[4]) for word in words]

    @cached_property
    def _joined(self) -> str:
        return " ".join(self._words)

    @cached_property
    def _starts(self) -> list[int]:
        """The number of the word at each character of `_joined`."""
        return [n for n, word in enumerate(self._words) for _ in range(len(word) + 1)]

    @cached_property
    def _numbered_tokens(self) -> list[tuple[int, str]]:
        return [(n, t) for n, word in enumerate(self._words) for t in _tokens(word)]

    def _box(self, first: int, last: int) -> Box:
        box = self._boxes[first]
        for other in self._boxes[first + 1 : last + 1]:
            box = box.around(other)
        return box

    def find(self, quote: str, kind: str = "text") -> list[Box]:
        """Every place where a single value is printed, in PyMuPDF's own order of words."""
        if not quote.strip() or len(quote) > MAX_QUOTE:
            return []
        found = [
            self._box(self._starts[match.start()], self._starts[match.end() - 1])
            for match in _pattern(quote, kind).finditer(self._joined)
        ]
        if not found and kind == "text":
            tokens = self._numbered_tokens
            wanted = _tokens(quote)
            start = _nearly_in(wanted, [t for _, t in tokens]) if wanted else None
            if start is not None:
                found = [self._box(tokens[start][0], tokens[start + len(wanted) - 1][0])]
        return found

    def has(self, quote: str) -> bool:
        """Is this quote on the page, in either order of words?"""
        if not quote.strip() or len(quote) > MAX_QUOTE:
            return False
        if contains(self._joined, quote) or contains(self._sorted, quote):
            return True
        wanted = _tokens(quote)
        return bool(wanted) and any(
            _nearly_in(wanted, _tokens(text)) is not None for text in (self._joined, self._sorted)
        )


# ---- One value ----


def value_problem(page: Page, raw: str, kind: str, evidence: str) -> str | None:
    """Why a value outside a table can't be trusted, or None."""
    if not page.readable:
        return "page_unreadable"
    if page.find(raw, kind) and contains(evidence, raw, kind) and page.has(evidence):
        return None
    return "evidence_not_found"


# ---- Table rows ----

Places = dict[str, list[Box]]
Problems = dict[str, str | None]


@dataclass(frozen=True)
class RowQuote:
    cells: Mapping[str, str]  # as printed; only those that are printed
    evidence: str


def row_problems(
    page: Page, rows: Sequence[RowQuote], kinds: Mapping[str, str], numbers: frozenset[str]
) -> list[Problems]:
    """For each row on one page: each cell's problem, or None.

    `numbers` are the cells that matter: they fix where the row is. Each must stand on the row's
    own line, beside its item code or description, and in the same column as in the other rows.
    """
    if not page.readable:
        return [dict.fromkeys(row.cells, "page_unreadable") for row in rows]
    taken: list[Box] = []
    places: list[Places] = []
    results: list[Problems] = []
    for row in rows:
        found = {name: page.find(raw, kinds[name]) for name, raw in row.cells.items()}
        line = _line_of(found, numbers, taken)
        if line is None:
            results.append(dict.fromkeys(row.cells, "evidence_not_found"))
            places.append({})
            continue
        taken.append(line)
        on_line = _place(found, line)
        problems: Problems = {
            name: None if on_line[name] else "wrong_row" if found[name] else "evidence_not_found"
            for name in row.cells
        }
        if not (on_line.get("item_code") or on_line.get("description")):
            problems = dict.fromkeys(row.cells, "wrong_row")
        elif not _quotes_row(page, row, kinds, numbers, line, on_line):
            for name in numbers & problems.keys():
                problems[name] = problems[name] or "evidence_not_found"
        results.append(problems)
        places.append(on_line)
    _check_columns(places, results, numbers)
    return results


def _line_of(found: Places, numbers: frozenset[str], taken: Sequence[Box]) -> Box | None:
    """The printed line that holds most of the row's cells and isn't another row's line."""
    best, most = None, 0
    for name in found.keys() & numbers:
        for box in found[name]:
            if any(box.beside(other) for other in taken):
                continue
            count = sum(any(b.beside(box) for b in boxes) for boxes in found.values())
            if count > most or (count == most and best and box.y0 < best.y0):
                best, most = box, count
    return best


def _place(found: Places, line: Box) -> Places:
    """Each cell's possible places on the line. Two cells never share one printed word, so a
    number that is printed once can't be both the quantity and the price."""
    on_line = {name: [b for b in boxes if b.beside(line)] for name, boxes in found.items()}
    used: list[Box] = []
    for name in sorted(on_line, key=lambda n: len(on_line[n])):
        free = [b for b in on_line[name] if b not in used]
        if free:
            used.append(free[0])
        else:
            on_line[name] = []
    return on_line


def _quotes_row(
    page: Page,
    row: RowQuote,
    kinds: Mapping[str, str],
    numbers: frozenset[str],
    line: Box,
    on_line: Places,
) -> bool:
    """Does the evidence quote this row's numbers, and nothing from another row?"""
    if len(row.evidence) > MAX_QUOTE:
        return False
    if not all(contains(row.evidence, row.cells[n], kinds[n]) for n in numbers if n in row.cells):
        return False
    area = line
    for name in ("item_code", "description"):  # the cells that can wrap onto other lines
        for box in on_line.get(name, [])[:1]:
            area = area.around(box)
    return all(any(box.beside(area) for box in page.find(token)) for token in _tokens(row.evidence))


def _check_columns(
    places: Sequence[Places], results: Sequence[Problems], numbers: frozenset[str]
) -> None:
    """Catches a quantity and a price that were swapped in one row. It can't see a swap in every
    row, or in a table with one row."""
    for name in numbers:
        cells = [(n, place[name]) for n, place in enumerate(places) if place.get(name)]
        for n, boxes in cells:
            others = [other for m, other in cells if m != n]
            aligned = sum(any(a.under(b) for a in boxes for b in other) for other in others)
            if others and aligned * 2 < len(others):
                results[n][name] = results[n][name] or "wrong_column"
