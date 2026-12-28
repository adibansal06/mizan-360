"""Every rule of the policy's table has a case that it alone stops. Without this, MATCHED could be
said about something that nobody checks."""

import re
from typing import Any

import pytest

from mizan.config import REPO_ROOT
from mizan.reconciliation import engine
from mizan.reconciliation.engine import ChargeIn
from tests.test_duplicates import other
from tests.test_engine import OURS, THEIRS, billed, order, ordered, printed, run, service, vendors
from tests.test_sums import INSIDE, ONE

assert REPO_ROOT is not None
POLICY = (REPO_ROOT / "docs" / "RECONCILIATION_POLICY.md").read_text("utf-8")
IN_THE_POLICY = re.findall(r"^\| `([A-Z_]+)` \|", POLICY, re.MULTILINE)


def _with(**sums: Any) -> dict[str, Any]:
    return {"printed": printed(ONE, **sums)}


DEAR = [billed("A", 100, "110.00")]
MANY = [billed("A", 101, "100.00")]
OFF = [billed("A", 100, "100.00", amount="10002.00")]
FREIGHT = [ChargeIn(description="Freight", amount="100.00")]
WITH_FREIGHT = {"tax_total": "1818", "igst": "1818", "grand_total": "11918"}
# Right in itself: the order says 18%, and the invoice charges 40% everywhere.
RATE_40 = {"igst_rate": "40", "igst": "4000", "tax_total": "4000", "grand_total": "14000"}
AT_18 = order(ordered("A", 100, "100.00", tax_rate="18"))
OTHER_COMPANY = "03ZQACK0000A1ZC"

# rule -> the only thing that is wrong, and the outcome that the policy gives it
STOPPED: dict[str, tuple[dict[str, Any], str]] = {
    "PRICE_VARIANCE": ({"lines": DEAR}, "MISMATCH"),
    "QTY_VS_RECEIVED": ({"lines": MANY}, "MISMATCH"),
    "QTY_VS_ORDERED": ({"lines": MANY, **service()}, "MISMATCH"),
    "LINE_ARITHMETIC": ({"lines": OFF}, "MISMATCH"),
    "TOTALS": (_with(grand_total="11810"), "MISMATCH"),
    "EXTRA_CHARGE": ({"charges": FREIGHT, **_with(**WITH_FREIGHT)}, "NEEDS_REVIEW"),
    "GST_RATE": (
        {"lines": [billed("A", 100, "100.00", tax_rate="40")], "order": AT_18, **_with(**RATE_40)},
        "NEEDS_REVIEW",
    ),
    "GST_HEAD": (_with(**INSIDE), "NEEDS_REVIEW"),
    "GSTIN_VALID": (_with(vendor_gstin="06ZQDCU0000D1ZM"), "NEEDS_REVIEW"),
    "BUYER": (_with(buyer_gstin=OTHER_COMPANY), "NEEDS_REVIEW"),
    "VENDOR_CONSISTENCY": (vendors(THEIRS, OURS), "MISMATCH"),
    "CURRENCY": ({"order": order(ordered("A", 100, "100"), currency="USD")}, "MISMATCH"),
    "UNIT": ({"order": order(ordered("A", 100, "100", unit="BOX"))}, "NEEDS_REVIEW"),
    "DUPLICATE_HARD": ({"copies": [other()]}, "HOLD"),
    "DUPLICATE_SOFT": ({"copies": [other("INV-2")]}, "NEEDS_REVIEW"),
    "TRUST_GATE": ({"unchecked": ["po_reference"]}, "NEEDS_REVIEW"),
}  # fmt: skip


def test_no_rule_of_the_policy_is_forgotten() -> None:
    assert len(IN_THE_POLICY) == 17
    # A partial invoice always passes, so there is nothing to stop.
    assert set(IN_THE_POLICY) == {*STOPPED, "PARTIAL_INVOICE"}


@pytest.mark.parametrize("rule", STOPPED)
def test_the_rule_alone_stops_an_invoice(rule: str) -> None:
    assert run().outcome == "MATCHED"  # the same invoice without the mistake
    assert run(order=AT_18).outcome == "MATCHED"
    changes, outcome = STOPPED[rule]
    result = run(**changes)
    assert [(r.rule, r.outcome) for r in result.reasons] == [(rule, outcome)]
    assert f"`{outcome}" in next(line for line in POLICY.splitlines() if f"| `{rule}` |" in line)


def test_a_partial_invoice_passes() -> None:
    lines = [billed("A", 30, "100.00")]
    assert run(lines=lines).outcome == "MATCHED"


def test_every_rule_is_built() -> None:
    assert engine.NOT_BUILT == ()
