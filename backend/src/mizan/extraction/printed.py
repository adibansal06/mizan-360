"""Is a value that a person gave printed anywhere on the document?

Weaker than the check of what the AI quoted (mizan.extraction.evidence): it doesn't say that the
value stands in the right place. It only finds values that nobody can see on the page.
"""

import re
from collections.abc import Sequence
from decimal import Decimal

from mizan.extraction.evidence import contains
from mizan.extraction.fields import NUMERIC
from mizan.extraction.parse import dates_in

# A whole number with its sign: not the 6205 in BR-6205-2RS, the 05 in 05/09/2026 or the 56 in 1,56.
_MINUS = "\\(-\\)|[-\u2212]|\\((?=[₹\\d.,\\s]+\\))"  # -20, (-) 20 or (20.00)
_NUMBER = re.compile(
    r"(?<![^\W_])(?<!\d[.,/])(?<![^\W_][-/])(?<![-\u2212])"
    rf"(?P<minus>(?:{_MINUS})\s*(?:₹|rs\.?|inr)?\s*)?"
    r"(?P<digits>\d[\d,]*(?:\.\d+)?)"
    r"(?![^\W_])(?![.,]\d)(?![-/][^\W_])",
    re.IGNORECASE,
)


def is_printed(pages: Sequence[str], kind: str, value: str) -> bool:
    """`pages`: the text of each. `value`: as stored, so a date is YYYY-MM-DD."""
    return any(_on(" ".join(page.split()), kind, value) for page in pages)


def _on(page: str, kind: str, value: str) -> bool:
    if kind in NUMERIC:
        return Decimal(value) in {_number(match) for match in _NUMBER.finditer(page)}
    if kind == "date":
        return value in dates_in(page)
    if kind == "currency" and value == "INR":
        return "₹" in page or bool(re.search(r"\b(?:rs|inr)\b", page, re.IGNORECASE))
    if kind == "supply":
        return bool(re.search(rf"\b{re.escape(value)}s?\b", page, re.IGNORECASE))
    return contains(page, value, kind)


def _number(match: re.Match[str]) -> Decimal:
    amount = Decimal(match["digits"].replace(",", ""))
    return -amount if match["minus"] else amount
