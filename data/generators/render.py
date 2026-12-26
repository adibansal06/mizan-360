"""Drawing helpers. Every printed value is recorded with its page, so the gold extraction is
exactly what the page shows."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from html import escape
from pathlib import Path
from typing import Literal

from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import Flowable, Paragraph, SimpleDocTemplate

FONTS = Path(__file__).parent / "fonts"
REGULAR, BOLD = "DejaVuSans", "DejaVuSans-Bold"  # reportlab's own fonts have no rupee sign
MARGIN = 36
WIDTH = A4[0] - 2 * MARGIN
Align = Literal["left", "center", "right"]
ALIGN: dict[Align, Literal[0, 1, 2]] = {"left": 0, "center": 1, "right": 2}
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
LONG_MONTHS = (
    "January February March April May June July August September October November December"
).split()


def register_fonts() -> None:
    for name in (REGULAR, BOLD):
        pdfmetrics.registerFont(TTFont(name, FONTS / f"{name}.ttf"))


# ---- Formatting ----


def indian(value: Decimal) -> str:
    """1234567.5 -> 12,34,567.50"""
    sign, (whole, paise) = "-" if value < 0 else "", f"{abs(value):.2f}".split(".")
    groups = [whole[-3:]]
    rest = whole[:-3]
    while rest:
        groups.insert(0, rest[-2:])
        rest = rest[:-2]
    return f"{sign}{','.join(groups)}.{paise}"


def date_with_month(value: date, separator: str = "-") -> str:
    return f"{value.day:02d}{separator}{MONTHS[value.month - 1]}{separator}{value.year}"


def date_in_numbers(value: date, form: str) -> str:
    if value.day <= 12:
        raise ValueError(f"{value} would be ambiguous in this layout; pick a day above 12")
    return value.strftime(form)


def date_with_dots(value: date) -> str:
    return date_in_numbers(value, "%d.%m.%Y")


def long_date(value: date) -> str:
    return f"{LONG_MONTHS[value.month - 1]} {value.day}, {value.year}"


ONES = (
    "Zero One Two Three Four Five Six Seven Eight Nine Ten Eleven Twelve Thirteen Fourteen "
    "Fifteen Sixteen Seventeen Eighteen Nineteen"
).split()
TENS = "- - Twenty Thirty Forty Fifty Sixty Seventy Eighty Ninety".split()


def _whole_in_words(n: int) -> str:
    if n < 20:
        return ONES[n]
    if n < 100:
        return TENS[n // 10] + (f" {ONES[n % 10]}" if n % 10 else "")
    for size, name in ((10**7, "Crore"), (10**5, "Lakh"), (1000, "Thousand"), (100, "Hundred")):
        if n >= size:
            rest = f" {_whole_in_words(n % size)}" if n % size else ""
            return f"{_whole_in_words(n // size)} {name}{rest}"
    raise AssertionError("unreachable")


def amount_in_words(value: Decimal) -> str:
    rupees, paise = divmod(int(value * 100), 100)
    end = f" and {_whole_in_words(paise)} Paise" if paise else ""
    return f"Rupees {_whole_in_words(rupees)}{end} Only"


# ---- Recorded text ----


@dataclass(frozen=True)
class Value:
    """A value as printed (`raw`) and normalised (`value`; None if it can't be, e.g. ambiguous)."""

    name: str
    raw: str
    value: str | None
    null_reason: str | None = None


Recorded = dict[str, tuple[Value, int]]  # name -> value and page


class Text(Paragraph):
    """A paragraph that records its values, with the page number, when it is drawn."""

    def __init__(self, parts: Sequence[str | Value], style: ParagraphStyle, log: Recorded) -> None:
        self.recorded_values = [part for part in parts if isinstance(part, Value)]
        self.log = log
        self.drawn = False
        text = "".join(part.raw if isinstance(part, Value) else part for part in parts)
        super().__init__(escape(text, quote=False), style)

    def wrap(self, avail_width: float, avail_height: float) -> tuple[float, float]:
        if self.minWidth() > avail_width:  # reportlab would break the word in two
            raise ValueError(f"too narrow for {self.getPlainText()!r}")
        return super().wrap(avail_width, avail_height)

    def draw(self) -> None:
        # A table that continues draws its header row again: only the first time counts.
        for value in [] if self.drawn else self.recorded_values:
            if value.name in self.log:
                raise ValueError(f"{value.name} is printed twice")
            self.log[value.name] = (value, self.canv.getPageNumber())
        self.drawn = True
        super().draw()


class Pen:
    """Makes `Text` in a given size, colour and alignment."""

    def __init__(self, log: Recorded, size: float) -> None:
        self.log, self.size = log, size

    def __call__(
        self,
        *parts: str | Value,
        bold: bool = False,
        align: Align = "left",
        size: float | None = None,
        color: str = "#000000",
    ) -> Text:
        size = size or self.size
        style = ParagraphStyle(
            "text",
            fontName=BOLD if bold else REGULAR,
            fontSize=size,
            leading=size * 1.3,
            alignment=ALIGN[align],
            textColor=HexColor(color),
        )
        return Text(parts, style, self.log)


def write_pdf(
    path: Path,
    title: str,
    author: str,
    story: Callable[[Recorded], list[Flowable]],
    running_text: str,
) -> tuple[Recorded, int]:
    """Draw the document twice: the first pass only counts the pages for "Page 1 of 2"."""
    pages = 0
    log: Recorded = {}
    for _ in range(2):
        total = pages
        log = {}

        def footer(canvas: Canvas, _doc: object, total: int = total) -> None:
            canvas.saveState()
            canvas.setFont(REGULAR, 7)
            canvas.drawString(MARGIN, 22, running_text)
            page = f"Page {canvas.getPageNumber()} of {total}"
            canvas.drawRightString(A4[0] - MARGIN, 22, page)
            canvas.restoreState()

        document = SimpleDocTemplate(
            str(path),
            pagesize=A4,
            leftMargin=MARGIN,
            rightMargin=MARGIN,
            topMargin=MARGIN,
            bottomMargin=MARGIN + 6,
            title=title,
            author=author,
            subject="",
            creator="",
            initialFontName=REGULAR,  # otherwise every page also lists Helvetica
            invariant=1,  # no timestamps or random IDs in the file
        )
        document.build(story(log), onFirstPage=footer, onLaterPages=footer)
        pages = document.page
    return log, pages
