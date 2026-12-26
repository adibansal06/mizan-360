"""Turns the AI's answer into values we can stand behind, or flags them.

Confidence comes only from these checks, never from the AI (ARCHITECTURE F3).
"""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from mizan.extraction import parse
from mizan.extraction.answer import CHARGE_CELLS, Answer, RowAnswer
from mizan.extraction.evidence import Page, RowQuote, row_problems, value_problem
from mizan.extraction.fields import SPECS, TAX_HEADS

# verified: found on the page, and a valid value. plausible: a valid value that wasn't found where
# the AI said. low: found or not, it isn't a valid value. missing: nothing was read.
Confidence = Literal["verified", "plausible", "low", "missing"]

_NUMBERS = {
    "lines": frozenset({"qty", "unit_price", "amount", "received_qty", "accepted_qty"}),
    "charges": frozenset({"amount"}),
}


@dataclass(frozen=True)
class Checked:
    raw_text: str | None  # as the AI read it; never changed afterwards
    value: str | None  # our reading of it
    confidence: Confidence
    problem: str | None  # why it isn't verified
    needs_check: bool  # critical and not verified: the document can't be trusted yet


@dataclass(frozen=True)
class CheckedField(Checked):
    page: int | None
    evidence: str | None


@dataclass(frozen=True)
class CheckedRow:
    page: int
    evidence: str
    cells: Mapping[str, Checked]


@dataclass(frozen=True)
class Reading:
    detected_type: str
    header: Mapping[str, CheckedField]
    lines: Sequence[CheckedRow]
    charges: Sequence[CheckedRow]
    unreadable_pages: Sequence[int]

    @property
    def needs_review(self) -> bool:
        rows = [*self.lines, *self.charges]
        return (
            not self.lines
            or bool(self.unreadable_pages)
            or any(field.needs_check for field in self.header.values())
            or any(cell.needs_check for row in rows for cell in row.cells.values())
        )


def _confidence(
    raw: str, kind: str, problem: str | None, dates: Sequence[str]
) -> tuple[str | None, Confidence, str | None]:
    try:
        value = parse.to_value(kind, raw, dates)
    except parse.Unreadable as exc:
        return None, "low", exc.code
    return value, "plausible" if problem else "verified", problem


def _rows(
    rows: Sequence[RowAnswer],
    pages: Sequence[Page],
    kinds: Mapping[str, str],
    critical: frozenset[str],
    numbers: frozenset[str],
    dates: Sequence[str],
) -> list[CheckedRow]:
    quotes = [
        RowQuote({name: raw for name, raw in row.cells.items() if raw.strip()}, row.evidence)
        for row in rows
    ]
    by_page: dict[int, list[int]] = defaultdict(list)
    for n, row in enumerate(rows):
        by_page[row.page].append(n)
    problems: dict[int, dict[str, str | None]] = {}
    for page_no, numbers_of_rows in by_page.items():
        if 1 <= page_no <= len(pages):
            on_page = [quotes[n] for n in numbers_of_rows]
            found = row_problems(pages[page_no - 1], on_page, kinds, numbers & kinds.keys())
        else:
            found = [dict.fromkeys(quotes[n].cells, "no_such_page") for n in numbers_of_rows]
        problems.update(zip(numbers_of_rows, found, strict=True))

    result = []
    for n, row in enumerate(rows):
        cells = {}
        for name, kind in kinds.items():
            if name in quotes[n].cells:
                raw = quotes[n].cells[name]
                value, sure, why = _confidence(raw, kind, problems[n][name], dates)
                cells[name] = Checked(
                    raw, value, sure, why, name in critical and sure != "verified"
                )
            else:
                why = "illegible" if name in row.illegible else "not_present"
                cells[name] = Checked(None, None, "missing", why, name in critical)
        result.append(CheckedRow(row.page, row.evidence, cells))
    return result


def check(answer: Answer, pages: Sequence[Page], doc_type: str) -> Reading:
    spec = SPECS[doc_type]
    dates = [found for page in pages for found in parse.numeric_dates(page.text)]
    header: dict[str, CheckedField] = {}
    for name, kind in spec.header.items():
        read = answer.header[name]
        if not read.raw_text.strip():
            why = read.null_reason if read.null_reason != "none" else "not_present"
            header[name] = CheckedField(None, None, "missing", why, False, None, None)
            continue
        if 1 <= read.page <= len(pages):
            problem = value_problem(pages[read.page - 1], read.raw_text, kind, read.evidence)
        else:
            problem = "no_such_page"
        value, sure, why_not = _confidence(read.raw_text, kind, problem, dates)
        header[name] = CheckedField(
            read.raw_text, value, sure, why_not, False, read.page, read.evidence
        )

    for name in _critical_header(doc_type, header):
        if header[name].confidence != "verified":
            header[name] = _flagged(header[name])
    return Reading(
        detected_type=answer.detected_type,
        header=header,
        lines=_rows(
            answer.lines, pages, spec.line, spec.critical_line, _NUMBERS["lines"], dates
        ),
        charges=_rows(
            answer.charges, pages, dict(zip(CHARGE_CELLS, ("text", "money"), strict=True)),
            frozenset({"amount"}), _NUMBERS["charges"], dates,
        ),
        unreadable_pages=[n for n, page in enumerate(pages, start=1) if not page.readable],
    )  # fmt: skip


def _critical_header(doc_type: str, header: Mapping[str, CheckedField]) -> set[str]:
    """Many invoices print each tax but no total tax. Then the taxes are what must be verified."""
    critical = set(SPECS[doc_type].critical_header)
    heads = {name for name in TAX_HEADS if name in header and header[name].raw_text is not None}
    if heads and header["tax_total"].raw_text is None:
        critical = (critical - {"tax_total"}) | heads
    return critical


def _flagged(field: CheckedField) -> CheckedField:
    return CheckedField(
        field.raw_text, field.value, field.confidence, field.problem, True, field.page,
        field.evidence,
    )  # fmt: skip
