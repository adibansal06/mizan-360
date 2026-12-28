"""Finds what the AI quoted on the page itself, among the words PyMuPDF read.

On a scan those are the words of OCR, and the AI never saw them. The rules are the same: nothing
that OCR misread is repaired, so such a value is flagged.

Spaces and upper or lower case don't matter. Words may differ a little. Digits must be the same.

A number in a table is proven by the page: it stands on the row's line, beside the item code or
the description, and in the same column as in the other rows. What the AI quoted may contain a
misread word, but no other digits and nothing from another row. A value outside the table has no
row or column to prove it, so there only a misread rupee sign is forgiven.
"""

import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from difflib import SequenceMatcher
from functools import cached_property
from typing import Any

from mizan.extraction.fields import NUMERIC

ALIKE = 0.9  # how close two words must be
MAX_QUOTE = 600  # characters; anything longer isn't a quote
LINE_GAP = 0.5  # between two lines of one cell, as part of the height of a word
WORD_GAP = 0.8  # between two words of one line, as part of the width of a letter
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

    def distance(self, other: "Box") -> float:
        """Between the middles of two lines."""
        return abs(self.y0 + self.y1 - other.y0 - other.y1) / 2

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


# What a rupee sign was misread as, such as a dagger or a bullet: not a letter, a digit, ordinary
# punctuation, a minus or another currency.
_MISREAD_SIGN = re.compile(r"[^\w\s!-/:-@\[-`{-~₹$€£¥¢\u2010-\u2015\u2212\u2018-\u201f]")


def _with_signs(text: str) -> str:
    """A misread sign is a rupee sign again, and each one stands right before its number."""
    return re.sub(r"₹\s*", "₹", _MISREAD_SIGN.sub("₹", text))


def _without_sign(raw: str) -> str:
    return raw.strip().removeprefix("₹").strip()


def _quoted(evidence: str, raw: str, kind: str) -> bool:
    """Is the value in the quote? Its rupee sign may be missing or misread there."""
    return contains(evidence, raw, kind) or (
        kind in NUMERIC and contains(evidence, _without_sign(raw), kind)
    )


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
    def _boxes_with_digits(self) -> list[Box]:
        words = zip(self._boxes, self._words, strict=True)
        return [box for box, word in words if any(c.isdigit() for c in word)]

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
        return [self._box(first, last) for first, last in self.spans(quote, kind)]

    def spans(self, quote: str, kind: str = "text") -> list[tuple[int, int]]:
        """The same places, as the numbers of their first and last word."""
        if not quote.strip() or len(quote) > MAX_QUOTE:
            return []
        found = [
            (self._starts[match.start()], self._starts[match.end() - 1])
            for match in _pattern(quote, kind).finditer(self._joined)
        ]
        if not found and kind == "text":
            tokens = self._numbered_tokens
            wanted = _tokens(quote)
            start = _nearly_in(wanted, [t for _, t in tokens]) if wanted else None
            if start is not None:
                found = [(tokens[start][0], tokens[start + len(wanted) - 1][0])]
        return found

    def numbers_in_columns(self, columns: Sequence[Box]) -> list[Box]:
        """What is printed in these columns on any line: the numbers of rows, and totals."""
        return [
            box for box in self._boxes_with_digits if any(box.under(column) for column in columns)
        ]

    @property
    def is_crowded(self) -> bool:
        """Too many words to look for the cells of its tables."""
        return len(self._boxes) > MAX_FUZZY_WORDS

    def starting_with(self, token: str) -> list[int]:
        """Every word that is this one, or nearly."""
        if self.is_crowded:
            return []
        first = {n: t for n, t in reversed(self._numbered_tokens)}
        return [n for n, printed in sorted(first.items()) if _same_word(printed, token)]

    def cell(self, first: int, last: int, others: Sequence[Box]) -> set[int]:
        """The words of the table cell that holds these words. It grows word by word and line by
        line while the gaps are small, and stops at a line that holds another row's numbers."""
        words = set(range(first, last + 1))
        if self.is_crowded:
            return words
        area = self._box(first, last)
        heights = sorted(self._boxes[n].y1 - self._boxes[n].y0 for n in words)
        height = heights[len(heights) // 2]
        letter = sum(self._boxes[n].x1 - self._boxes[n].x0 for n in words) / max(
            1, sum(len(self._words[n]) for n in words)
        )
        left = {n: box for n, box in enumerate(self._boxes) if n not in words}
        while True:
            more = {
                n
                for n, box in left.items()
                if max(box.y0 - area.y1, area.y0 - box.y1) <= LINE_GAP * height
                and (
                    (box.under(area) and not box.beside(area))
                    or any(
                        box.beside(self._boxes[m])
                        and max(box.x0 - self._boxes[m].x1, self._boxes[m].x0 - box.x1)
                        <= WORD_GAP * letter
                        for m in words
                    )
                )
            }
            stops = {n for n in more if any(left[n].beside(other) for other in others)}
            for n in stops:
                del left[n]
            more -= stops
            if not more:
                return words
            words |= more
            for n in more:
                area = area.around(left.pop(n))

    def heading(self, column: Box, top: float) -> str:
        """The nearest words above the table's first row in this column. Empty if none are found, or
        if they belong to more than one cell."""
        above = [
            n
            for n, box in enumerate(self._boxes)
            if box.y1 <= top and box.under(column) and not any(c.isdigit() for c in self._words[n])
        ]
        if not above:
            return ""
        nearest = max(above, key=lambda n: self._boxes[n].y1)
        cell = self.cell(nearest, nearest, ())
        same_line = {n for n in above if self._boxes[n].beside(self._boxes[nearest])}
        if not same_line <= cell:
            return ""
        text = " ".join(self._words[n] for n in self._in_order(cell))
        return " ".join(re.sub(r"([%₹])|[^\w\s]|_", r" \1 ", text).casefold().split())

    def box_of(self, words: Collection[int]) -> Box:
        first, *others = words
        box = self._boxes[first]
        for n in others:
            box = box.around(self._boxes[n])
        return box

    def _in_order(self, words: Collection[int]) -> list[int]:
        """The words of one cell, line by line. A PDF can print the rest of a wrapped cell after
        the numbers beside it, so its own order of words doesn't help."""
        lines: list[list[int]] = []
        for n in sorted(words, key=lambda n: self._boxes[n].y0):
            if lines and self._boxes[n].beside(self._boxes[lines[-1][0]]):
                lines[-1].append(n)
            else:
                lines.append([n])
        return [n for line in lines for n in sorted(line, key=lambda n: self._boxes[n].x0)]

    def in_reading_order(self, words: Collection[int]) -> list[tuple[int, str]]:
        return [(n, token) for n in self._in_order(words) for token in _tokens(self._words[n])]

    def has(self, quote: str) -> bool:
        """Is this quote on the page, in either order of words?"""
        if not quote.strip() or len(quote) > MAX_QUOTE:
            return False
        if contains(self._joined, quote) or contains(self._sorted, quote):
            return True
        wanted = _tokens(_with_signs(quote))
        return bool(wanted) and any(
            _nearly_in(wanted, _tokens(re.sub(r"₹\s*", "₹", text))) is not None
            for text in (self._joined, self._sorted)
        )


# ---- One value ----


def value_problem(page: Page, raw: str, kind: str, evidence: str) -> str | None:
    """Why a value outside a table can't be trusted, or None."""
    if not page.readable:
        return "page_unreadable"
    if page.find(raw, kind) and _quoted(evidence, raw, kind) and page.has(evidence):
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
        columns = [box for name in numbers for box in on_line.get(name, [])]
        others = [box for box in page.numbers_in_columns(columns) if not box.beside(line)]
        cell = _description_cell(page, row, line, columns, others)
        if cell:
            problems |= cell.problems
        codes = found.get("item_code", [])
        code_here = any(box.beside(line) for box in codes) or bool(
            cell and "item_code" in cell.problems
        )
        # A code that is printed elsewhere says that these are another row's numbers.
        if not code_here and (codes or not (cell and cell.proves)):
            problems = dict.fromkeys(row.cells, "wrong_row")
        elif not _quotes_row(page, row, kinds, numbers, _area(line, cell, others)):
            for name in numbers & problems.keys():
                problems[name] = problems[name] or "evidence_not_found"
        results.append(problems)
        places.append(on_line)
    _check_columns(places, results, numbers)
    _check_headings(page, taken, places, results, numbers)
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


@dataclass(frozen=True)
class _Cell:
    """The printed cell that holds a row's description, and what that says about the text cells."""

    box: Box
    problems: Problems
    proves: bool  # that the numbers beside it are this row's, also without an item code


def _description_cell(
    page: Page, row: RowQuote, line: Box, columns: Sequence[Box], others: Sequence[Box]
) -> _Cell | None:
    """None if this row's description doesn't stand beside its numbers."""
    raw = row.cells.get("description", "")
    tokens = _tokens(raw)
    if not tokens:
        return None
    for first, last in page.spans(raw):
        if page.box_of(range(first, last + 1)).beside(line):
            ours, words = set(range(first, last + 1)), page.cell(first, last, others)
            cell = _judged(page, row, ours, words, line)
            if cell.proves:
                return cell
            fits = [fit for fit in _fits(page, tokens, columns) if fit.same == len(tokens)]
            return replace(cell, proves=len(fits) == 1 and fits[0].line.beside(line))

    # Not printed in one piece. Compare it with the printed cells that begin with the same words.
    # The longest one counts, also when it is in another row.
    fits = _fits(page, tokens, columns)
    most = max((fit.same for fit in fits), default=0)
    longest = [fit for fit in fits if fit.same == most]
    if most < len(tokens):
        # The AI added something, such as a note that is printed below the row. Then only a cell
        # that has nothing else fits.
        longest = [
            fit
            for fit in longest
            if most >= 2
            and {n for n, _ in fit.printed[most:]} <= _other_cells(page, row, fit.cell, line)[0]
        ]
    for fit in longest:
        if fit.line.beside(line):
            ours = {n for n, _ in fit.printed[:most]}
            cell = _judged(page, row, ours, fit.cell, line)
            if most == len(tokens):
                return replace(cell, proves=cell.proves or len(longest) == 1)
            problems = {**cell.problems, "description": "evidence_not_found"}
            return _Cell(cell.box, problems, len(longest) == 1)
    return None


@dataclass(frozen=True)
class _Fit:
    """A printed row whose description has the first `same` words of ours, one after the other."""

    line: Box  # one of the row's numbers
    cell: set[int]
    printed: list[tuple[int, str]]  # the cell's words, from the first one that is the same
    same: int


def _fits(page: Page, tokens: Sequence[str], columns: Sequence[Box]) -> list[_Fit]:
    numbers = page.numbers_in_columns(columns)
    found = []
    for start in page.starting_with(tokens[0]):
        here = page.box_of([start])
        beside = [box for box in numbers if box.beside(here)]
        # The first line of a tall cell can stand above the row's numbers.
        near = beside[:1] or sorted(numbers, key=here.distance)
        lines: list[Box] = []
        for box in near:
            if len(lines) < 2 and not any(box.beside(line) for line in lines):
                lines.append(box)
        for line in lines:
            cell = page.cell(start, start, [box for box in numbers if not box.beside(line)])
            if not page.box_of(cell).beside(line):
                continue
            printed = page.in_reading_order(cell)
            printed = printed[next(k for k, (n, _) in enumerate(printed) if n == start) :]
            same = 0
            while same < min(len(printed), len(tokens)) and _same_word(
                printed[same][1], tokens[same]
            ):
                same += 1
            found.append(_Fit(line, cell, printed, same))
            break
    return found


def _other_cells(
    page: Page, row: RowQuote, cell: set[int], line: Box
) -> tuple[set[int], dict[str, bool]]:
    """The item code and the HSN code can be printed under the description, in the same cell. Their
    words, and for each whether it also stands in a column of its own."""
    words: set[int] = set()
    names = {}
    for name in ("item_code", "hsn_sac"):
        places = [set(range(a, b + 1)) for a, b in page.spans(row.cells.get(name, ""))]
        if inside := [place for place in places if place <= cell]:
            words = words.union(*inside)
            names[name] = any(page.box_of(p).beside(line) for p in places if not p <= cell)
    return words, names


def _judged(page: Page, row: RowQuote, ours: set[int], cell: set[int], line: Box) -> _Cell:
    others, names = _other_cells(page, row, cell, line)
    problems: Problems = dict.fromkeys(names)
    if ours & others and not all(names.values()):
        problems["description"] = "holds_another_cell"
    elif cell - ours - others:
        problems["description"] = "may_be_incomplete"
    else:
        problems["description"] = None
    whole = not cell - ours - others and not page.is_crowded
    if not whole:
        problems["description"] = problems["description"] or "may_be_incomplete"
    return _Cell(page.box_of(cell), problems, whole)


def _area(line: Box, cell: _Cell | None, others: Sequence[Box]) -> Box:
    """Where this row's text can stand: its line, its cells that wrap, and notes below it, down to
    the next line with numbers."""
    area = line.around(cell.box) if cell else line
    below = [box.y0 for box in others if box.y0 >= area.y1]
    return Box(area.x0, area.y0, area.x1, max(area.y1, min(below))) if below else area


def _quotes_row(
    page: Page, row: RowQuote, kinds: Mapping[str, str], numbers: frozenset[str], area: Box
) -> bool:
    """Does the evidence quote this row's numbers, and nothing from another row? A misread word is
    no harm, because the page itself has shown where the numbers stand."""
    if len(row.evidence) > MAX_QUOTE:
        return False
    evidence = " ".join(_unstuck(page, word) for word in row.evidence.split())
    if not all(_quoted(evidence, row.cells[n], kinds[n]) for n in numbers if n in row.cells):
        return False
    return not any(_foreign(page, token, area) for token in _tokens(evidence))


def _unstuck(page: Page, word: str) -> str:
    """The amount and the word in `5,200.00pressure`, if that isn't printed as one word."""
    parts = re.fullmatch(r"(\d[\d,]*\.\d\d)([^\W\d_]{2,}\W*)", word)
    if not parts or page.find(word) or not (page.find(parts[1]) and page.find(parts[2])):
        return word
    return f"{parts[1]} {parts[2]}"


def _foreign(page: Page, token: str, area: Box) -> bool:
    token = _with_signs(token).replace("₹", "")
    if not token:
        return False
    if places := page.find(token):
        return not any(box.beside(area) for box in places)
    return not token.isalpha()  # other digits, a minus or another currency are never a misreading


def _check_columns(
    places: Sequence[Places], results: Sequence[Problems], numbers: frozenset[str]
) -> None:
    """Catches a quantity and a price that were swapped in one row. It can't see a swap in every
    row, or in a table with one row; there only the headings help."""
    for name in numbers:
        cells = [(n, place[name]) for n, place in enumerate(places) if place.get(name)]
        for n, boxes in cells:
            others = [other for m, other in cells if m != n]
            aligned = sum(any(a.under(b) for a in boxes for b in other) for other in others)
            if others and aligned * 2 < len(others):
                results[n][name] = results[n][name] or "wrong_column"


# A heading that says what a column holds, and that isn't a quantity, price or amount. The whole
# heading must fit: "Amount less discount" and "Rate excl. GST" are the row's own numbers.
_OTHER_COLUMN = re.compile(
    r"(less )?(disc|discount|gst|cgst|sgst|igst|tax|rejected)"
    r"( (%|₹|rs|inr|in|rate|amt|amount|qty))*|%"
)


def _check_headings(
    page: Page,
    lines: Sequence[Box],
    places: Sequence[Places],
    results: Sequence[Problems],
    numbers: frozenset[str],
) -> None:
    """Catches a discount or a tax rate that was read as the price, also in every row or in a table
    with one row, where no other row shows the right column."""
    if not lines:
        return
    top = min(line.y0 for line in lines)
    for place, problems in zip(places, results, strict=True):
        for name in numbers & place.keys():
            boxes = place[name]
            if boxes and all(_OTHER_COLUMN.fullmatch(page.heading(b, top)) for b in boxes):
                problems[name] = problems[name] or "wrong_column"
