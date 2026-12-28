"""Scores the results of matching against the dataset's labels: the outcome, every reason, every
flag and every line. Some cases have two problems with the same outcome, so the outcome alone could
be right by luck. Pure: the results come from whoever ran the matching (backend/tests).
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

# Labels beside a reason (docs/edge-cases.md). Mizan says the first two as the code of a reason...
_FLAG_CODES = frozenset({"wrong_tax_head", "tax_rate_mismatch"})
# ...and these as the problem of a field that a person must check.
_FLAG_PROBLEMS = frozenset({"ambiguous_date", "ambiguous_amount", "invalid_gstin"})


@dataclass(frozen=True)
class Found:
    """What Mizan stored for one invoice."""

    outcome: str
    # (outcome, rule, code, line, difference)
    reasons: Sequence[tuple[str, str | None, str | None, int | None, Decimal | None]]
    # (line, order line, mode, outcome, receipt files)
    lines: Sequence[tuple[int, str | None, str | None, str | None, Sequence[str]]]
    problems: Iterable[str] = field(default=())  # of the invoice's critical fields


def differences(found: Found, label: Mapping[str, Any]) -> list[str]:
    """In words, what differs from the label. Empty: everything is right."""
    pairs = {
        "outcome": (found.outcome, label["outcome"]),
        "reasons": (
            _sorted((outcome, rule, None if code in _FLAG_CODES else code, line, difference)
                    for outcome, rule, code, line, difference in found.reasons),
            _sorted((r["outcome"], r["rule"], r["code"], r["line"],
                     None if r["difference"] is None else Decimal(r["difference"]))
                    for r in label["reasons"]),
        ),
        "flags": (
            sorted({code for _, _, code, _, _ in found.reasons if code in _FLAG_CODES}
                   | (set(found.problems) & _FLAG_PROBLEMS)),
            sorted(label["flags"]),
        ),
        "lines": (
            _sorted((line, order, mode, outcome, tuple(sorted(receipts)))
                    for line, order, mode, outcome, receipts in found.lines),
            _sorted((x["line"], None if x["po_line"] is None else str(x["po_line"]), x["mode"],
                     x["outcome"], tuple(sorted(x["grns"])))
                    for x in label["lines"]),
        ),
    }  # fmt: skip
    return [f"{name}: {ours}, expected {right}" for name, (ours, right) in pairs.items()
            if ours != right]  # fmt: skip


def _sorted(rows: Iterable[tuple[Any, ...]]) -> list[tuple[Any, ...]]:
    return sorted(rows, key=repr)
