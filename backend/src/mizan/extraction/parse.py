"""Turns text as printed into a value. The AI never does this.

A text that can be read in two ways, or that isn't valid, raises Unreadable. Nothing is guessed or
repaired. Values are strings, so an amount is never a float; Decimal is used where they are used.
"""

import re
from collections.abc import Callable, Iterable
from datetime import date

GSTIN_ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


class Unreadable(Exception):
    """The code says why. It never contains the text itself."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def pan_of(gstin: str) -> str:
    """The company, whichever state the GSTIN is from."""
    return gstin[2:12]


# ---- Numbers ----

_CURRENCY_MARK = r"(?:₹|rs\.?|inr|usd|eur|gbp|\$|€|£)"
_PLAIN = re.compile(r"\d+(?:\.\d+)?")
_INDIAN = re.compile(r"\d{1,2}(?:,\d{2})*,\d{3}(?:\.\d+)?")
_WESTERN = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?")


def _number(raw: str, invalid: str) -> str:
    text = re.sub(rf"^{_CURRENCY_MARK}\s*|\s*{_CURRENCY_MARK}$", "", raw.strip(), flags=re.I)
    text = text.removesuffix("/-").strip()
    sign = ""
    if minus := re.match(r"(?:\(-\)|[-\u2212])\s*", text):
        sign, text = "-", text[minus.end() :]
        text = re.sub(rf"^{_CURRENCY_MARK}\s*", "", text, flags=re.I)
    if any(form.fullmatch(text) for form in (_PLAIN, _INDIAN, _WESTERN)) and text.isascii():
        return sign + text.replace(",", "")
    # Separators in an order we don't know, spaces between digits, or brackets, which can mean a
    # negative amount.
    if text.isascii() and re.fullmatch(r"\(?\d[\d.,]*\)?|\d{1,3}(?: \d{2,3})+", text):
        raise Unreadable("ambiguous_amount")
    raise Unreadable(invalid)


def _money(raw: str) -> str:
    value = _number(raw, "invalid_amount")
    if re.search(r"\.\d{3,}$", value):  # 1.234 is one thousand and more in some countries
        raise Unreadable("ambiguous_amount")
    return value


def _rate(raw: str) -> str:
    value = re.sub(r"\s*%$", "", raw.strip())
    if not re.fullmatch(r"\d{1,2}(\.\d+)?|100(\.0+)?", value, re.ASCII):
        raise Unreadable("invalid_rate")
    return value


# ---- Dates ----

_MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
_ISO = re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})", re.ASCII)
_NUMERIC = re.compile(r"(\d{1,2})([./-])(\d{1,2})\2(\d{4}|\d{2})", re.ASCII)
_DAY_MONTH = re.compile(r"(\d{1,2})(?:st|nd|rd|th)?[\s./-]*([a-z]+)[\s.,/-]*(\d{4}|\d{2})", re.I)
_MONTH_DAY = re.compile(r"([a-z]+)[\s.]*(\d{1,2})(?:st|nd|rd|th)?[\s,]+(\d{4})", re.I)


def numeric_dates(text: str) -> list[str]:
    """Every date such as 08/09/2026 in a text. They can settle which part is the day."""
    return [m[0] for m in re.finditer(rf"(?<![\d./-]){_NUMERIC.pattern}(?![\d/-])", text, re.ASCII)]


def dates_in(text: str) -> set[str]:
    """Every date that a text could mean. 05/09/2026 gives two, because it can be read in two ways.
    Only to look up a date that a person has given; a date is never read like this."""
    found = set()
    for form in (_ISO, _NUMERIC, _DAY_MONTH, _MONTH_DAY):
        # From every position, so that "5 Nos 28-Aug-2026" isn't taken as one date and skipped.
        pattern = rf"(?<![^\W_])(?<!\d[./-])(?=({form.pattern})(?![^\W_]))"
        # The numbered group in _NUMERIC moves up by one.
        for match in re.finditer(pattern.replace(r"\2", r"\3"), text, re.ASCII | re.IGNORECASE):
            mark = _NUMERIC.fullmatch(match[1])
            for clue in ("31{0}01{0}2000", "01{0}31{0}2000") if mark else ("",):  # day, month first
                try:
                    found.add(_date(match[1], [clue.format(mark[2])] if mark else ()))
                except Unreadable:
                    continue
    return found


def _iso(year: str, month: int, day: int) -> str:
    try:
        return date(int(year) + (2000 if len(year) == 2 else 0), month, day).isoformat()
    except ValueError:
        raise Unreadable("invalid_date") from None


def _month(name: str) -> int:
    full = "january february march april may june july august september october november december"
    if len(name) >= 3 and any(month.startswith(name.lower()) for month in full.split()):
        return _MONTHS.index(name[:3].lower()) + 1
    raise Unreadable("invalid_date")


def _order(dates: Iterable[str], separator: str) -> str | None:
    """'day' or 'month' first, if the other dates in the same style prove exactly one of them."""
    proven = set()
    for other in dates:
        match = _NUMERIC.fullmatch(other)
        if match and match[2] == separator:
            if int(match[1]) > 12 >= int(match[3]):
                proven.add("day")
            elif int(match[3]) > 12 >= int(match[1]):
                proven.add("month")
    return proven.pop() if len(proven) == 1 else None


def _date(raw: str, dates: Iterable[str]) -> str:
    text = " ".join(raw.split())
    if match := _ISO.fullmatch(text):
        return _iso(match[1], int(match[2]), int(match[3]))
    if match := _NUMERIC.fullmatch(text):
        first, second, year = int(match[1]), int(match[3]), match[4]
        order = "day"
        if first <= 12 and second <= 12 and first != second:
            found = _order(dates, match[2])
            if found is None:
                raise Unreadable("ambiguous_date")
            order = found
        elif second > 12:
            order = "month"
        day, month = (first, second) if order == "day" else (second, first)
        return _iso(year, month, day)
    if match := _DAY_MONTH.fullmatch(text):
        return _iso(match[3], _month(match[2]), int(match[1]))
    if match := _MONTH_DAY.fullmatch(text):
        return _iso(match[3], _month(match[1]), int(match[2]))
    raise Unreadable("invalid_date")


# ---- Everything else ----


def _gstin(raw: str) -> str:
    """Structure, then the check digit (mod 36)."""
    text = "".join(raw.split()).upper()
    if not re.fullmatch(r"\d{2}[A-Z]{5}\d{4}[A-Z][0-9A-Z]Z[0-9A-Z]", text, re.ASCII):
        raise Unreadable("invalid_gstin")
    total = 0
    for position, char in enumerate(text[:14]):
        product = GSTIN_ALPHABET.index(char) * (1 + position % 2)
        total += product // 36 + product % 36
    if text[14] != GSTIN_ALPHABET[-total % 36]:
        raise Unreadable("invalid_gstin")
    return text


def _currency(raw: str) -> str:
    text = raw.strip().upper()
    if text in ("₹", "RS", "RS.", "INR"):
        return "INR"
    if re.fullmatch(r"[A-Z]{3}", text, re.ASCII):
        return text
    raise Unreadable("unknown_currency")


def _place(raw: str) -> str:
    """The GST state code printed with the name, such as Punjab (03)."""
    codes = re.findall(r"(?<!\d)\d{2}(?!\d)", raw, re.ASCII)
    if len(codes) != 1:
        raise Unreadable("no_state_code")
    return str(codes[0])


def _supply(raw: str) -> str:
    text = raw.strip().lower()
    if text in ("goods", "service", "services"):
        return text.removesuffix("s") if text == "services" else text
    raise Unreadable("unknown_supply")


_SIMPLE: dict[str, Callable[[str], str]] = {
    "text": lambda raw: " ".join(raw.split()),
    "money": _money,
    "price": lambda raw: _number(raw, "invalid_amount"),
    "quantity": lambda raw: _number(raw, "invalid_quantity"),
    "rate": _rate,
    "gstin": _gstin,
    "currency": _currency,
    "place": _place,
    "supply": _supply,
    "unit": lambda raw: " ".join(raw.split()).upper().rstrip("."),
}


def to_value(kind: str, raw: str, dates: Iterable[str] = ()) -> str:
    """`dates`: the numeric dates on the document, for a date that could be read in two ways."""
    return _date(raw, dates) if kind == "date" else _SIMPLE[kind](raw)
