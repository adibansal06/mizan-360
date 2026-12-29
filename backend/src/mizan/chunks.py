"""Cuts a policy document into its sections (docs/ARCHITECTURE.md F7). The text is the PDF's own."""

import re
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass

from mizan.pdf import Line

# Saved with every section. Change it whenever this file can give another result.
CHUNKER_VERSION = "headings-1"

EDGE = 0.08  # the top and bottom part of a page where a header or footer can stand
_NUMBERED = re.compile(r"\d+(\.\d+)*\.? \S")


@dataclass(frozen=True)
class Section:
    page_no: int
    heading: str
    text: str  # one paragraph on each line


def cut(lines: Sequence[Line]) -> list[Section]:
    """One for each heading: a larger, bold line that starts with a number. A section that goes on
    after a page break gives one more with the same heading, so each is on exactly one page. What
    stands before the first heading (title, dates) isn't a section."""
    body = _body_size(lines)
    running = _headers_and_footers(lines, body)
    sections: list[Section] = []
    heading: str | None = None
    page_no = 0
    paragraphs: dict[int, list[str]] = {}

    def finish() -> None:
        if heading is not None and paragraphs:
            text = "\n".join(" ".join(parts) for parts in paragraphs.values())
            sections.append(Section(page_no, heading, text))

    for line in lines:
        if line in running:
            continue
        is_heading = line.bold and line.size > body * 1.1 and _NUMBERED.match(line.text)
        if is_heading or line.page_no != page_no:
            finish()
            page_no, paragraphs = line.page_no, {}
        if is_heading:
            heading = line.text
        else:
            paragraphs.setdefault(line.paragraph, []).append(line.text)
    finish()
    return sections


def _body_size(lines: Sequence[Line]) -> float:
    letters: Counter[float] = Counter()
    for line in lines:
        letters[line.size] += len(line.text)
    return letters.most_common(1)[0][0] if letters else 0


def _headers_and_footers(lines: Sequence[Line], body: float) -> set[Line]:
    """At the edge of a page, and in small print or the same on another page but for its number."""
    at_the_edge = [line for line in lines if line.bottom <= EDGE or line.top >= 1 - EDGE]
    pages: defaultdict[str, set[int]] = defaultdict(set)
    for line in at_the_edge:
        pages[_without_numbers(line.text)].add(line.page_no)
    return {
        line
        for line in at_the_edge
        if line.size < body * 0.9 or len(pages[_without_numbers(line.text)]) > 1
    }


def _without_numbers(text: str) -> str:
    return re.sub(r"\d+", "#", text)
