"""Sums, tax, currency and units, on made-up numbers (docs/RECONCILIATION_POLICY.md, section 3)."""

from decimal import Decimal
from typing import Any

import pytest

from mizan.reconciliation.engine import ChargeIn, InvoiceLineIn, Result, RuleConfig
from tests.test_engine import POLICY, billed, found, order, ordered, printed, run

ONE = [billed("A", 100, "100.00")]  # 10,000.00, and 18% of it is 1,800.00


def totals(lines: list[InvoiceLineIn] | None = None, **changes: Any) -> Result:
    """The invoice of test_engine with other printed sums."""
    names = ("charges", "unsure", "unchecked", "config", "order")
    more: dict[str, Any] = {name: changes.pop(name) for name in names if name in changes}
    rows = lines or ONE
    config = more.pop("config", None)
    given = {"lines": rows, "printed": printed(rows, **changes), **more}
    return run(config, **given) if config else run(**given)


def only(result: Result) -> Any:
    [reason] = result.reasons
    return reason


# ---- LINE_ARITHMETIC ----


@pytest.mark.parametrize(
    ("amount", "outcome"),
    [
        ("10000.00", "MATCHED"),
        ("10001.00", "MATCHED_WITHIN_TOLERANCE"),
        ("9999.00", "MATCHED_WITHIN_TOLERANCE"),
        ("10001.01", "MISMATCH"),
        ("9998.99", "MISMATCH"),
    ],
)
def test_quantity_times_price(amount: str, outcome: str) -> None:
    result = totals([billed("A", 100, "100.00", amount=amount)])
    assert found(result) == ([] if outcome == "MATCHED" else [(outcome, "LINE_ARITHMETIC", 1)])
    if result.reasons:
        assert result.reasons[0].difference == abs(Decimal(amount) - 10000)
        assert result.reasons[0].limits == {"line_abs": "1.00"}


def test_the_sentence_shows_the_sum() -> None:
    row = billed("A", 100, "100.00", discount="250.00", amount="9800.00")
    assert only(totals([row])).sentence == (
        "Line 1: 100 x ₹100.00 less a discount of ₹250.00 is ₹9,750.00, but the amount is"
        " ₹9,800.00. The difference of ₹50.00 is over the limit of ₹1.00."
    )


def test_a_discount_on_the_row() -> None:
    for discount in ("250.00", "-250.00"):  # some print it with a minus. It never adds
        row = billed("A", 100, "100.00", discount=discount, amount="9750.00")
        assert totals([row]).outcome == "MATCHED"


def about(result: Result, rule: str) -> list[Any]:
    return [reason.outcome for reason in result.reasons if reason.rule == rule]


def test_half_a_paisa_rounds_up() -> None:  # TAX-11
    row = billed("A", "0.5", "100.01", amount="50.01")  # 50.005
    assert about(totals([row]), "LINE_ARITHMETIC") == []


def test_the_total_with_tax_in_every_row() -> None:
    rows = [billed("A", 60, "100.00", 1, amount="7080.00"),
            billed("B", 10, "50.00", 2, amount="590.00")]  # fmt: skip
    right = printed([billed("A", 60, "100.00"), billed("B", 10, "50.00", 2)])
    result = run(
        lines=rows, printed=right,
        order=order(ordered("A", 60, "100.00"), ordered("B", 10, "50.00", 2)),
    )  # fmt: skip
    wrong = [r for r in found(result) if r[1] == "LINE_ARITHMETIC"]
    assert wrong == [("MISMATCH", "LINE_ARITHMETIC", 1), ("MISMATCH", "LINE_ARITHMETIC", 2)]


# ---- TOTALS ----


@pytest.mark.parametrize(
    ("off", "outcome"),
    [
        ("0", "MATCHED"),
        ("0.60", "MATCHED_WITHIN_TOLERANCE"),
        ("1.00", "MATCHED_WITHIN_TOLERANCE"),
        ("-1.00", "MATCHED_WITHIN_TOLERANCE"),
        ("1.01", "MISMATCH"),
        ("-1.01", "MISMATCH"),
        ("10", "MISMATCH"),
    ],
)
def test_the_grand_total(off: str, outcome: str) -> None:
    result = totals(grand_total=11800 + Decimal(off))
    assert found(result) == ([] if outcome == "MATCHED" else [(outcome, "TOTALS", None)])
    if result.reasons:
        assert result.reasons[0].difference == abs(Decimal(off))
        assert result.reasons[0].limits == {"total_abs": "1.00"}


def test_the_limits_come_from_the_policy() -> None:
    wide = RuleConfig.model_validate({**POLICY, "total_abs": "10", "line_abs": "10"})
    assert totals(grand_total="11810", config=wide).outcome == "MATCHED_WITHIN_TOLERANCE"
    row = billed("A", 100, "100.00", amount="10010")
    assert totals([row], config=wide).outcome == "MATCHED_WITHIN_TOLERANCE"


def test_the_subtotal_read_as_the_grand_total() -> None:
    reason = only(totals(grand_total="10000.00"))
    assert (reason.outcome, reason.rule, reason.difference) == ("MISMATCH", "TOTALS", 1800)
    assert reason.sentence == (
        "Subtotal ₹10,000.00 + tax ₹1,800.00 is ₹11,800.00, but the grand total is ₹10,000.00."
        " The difference of ₹1,800.00 is over the limit of ₹1.00."
    )


def test_a_missing_row() -> None:
    both = [billed("A", 60, "100.00"), billed("B", 10, "50.00", 2)]
    result = run(lines=both[:1], printed=printed(both), order=order(ordered("A", 60, "100.00")))
    reason = only(result)
    assert (reason.outcome, reason.rule, reason.difference) == ("MISMATCH", "TOTALS", 500)
    assert reason.sentence.startswith("The lines add up to ₹6,000.00, but the subtotal is")


def test_igst_that_is_also_given_as_the_total_tax_counts_once() -> None:
    assert totals(tax_total="1800.00", igst="1800.00").outcome == "MATCHED"
    assert totals(tax_total=None).outcome == "MATCHED"  # only the separate tax is printed
    reason = only(totals(tax_total="1800.00", igst="1700.00"))
    assert (reason.outcome, reason.rule, reason.difference) == ("MISMATCH", "TOTALS", 100)


def test_cgst_and_sgst() -> None:
    same_state: dict[str, Any] = {
        "vendor_gstin": "03ZQACK0000A1ZC", "igst": None, "igst_rate": None,
        "cgst": "900.00", "sgst": "900.00", "cgst_rate": "9", "sgst_rate": "9",
    }  # fmt: skip
    for total in ("1800.00", None):
        assert totals(tax_total=total, **same_state).outcome == "MATCHED"


def test_a_tax_that_does_not_follow_from_its_rate() -> None:
    """The sums agree with each other, but 20% was taken instead of 18%."""
    reason = only(totals(tax_total="2000", igst="2000", grand_total="12000"))
    assert (reason.outcome, reason.rule, reason.difference) == ("MISMATCH", "TOTALS", 200)
    assert reason.sentence.startswith("GST of 18% on ₹10,000.00 is ₹1,800.00, but the tax is")


def test_tax_rounded_on_each_line_or_once_is_both_right() -> None:
    rows = [billed("A", 1, "10.03", n) for n in (1, 2, 3)]  # 1.8054 each, 5.4162 together
    for tax in ("5.42", "5.43"):
        result = totals(rows, tax_total=tax, igst=tax, grand_total=Decimal("30.09") + Decimal(tax))
        assert "TOTALS" not in {r.rule for r in result.reasons}


def test_the_printed_round_off_is_used() -> None:
    row = [billed("A", 100, "100.03")]  # 10,003.00 + 1,800.54 = 11,803.54
    assert about(totals(row, grand_total="11804.00"), "TOTALS") == ["MATCHED_WITHIN_TOLERANCE"]
    assert about(totals(row, grand_total="11804.00", round_off="0.46"), "TOTALS") == []
    assert about(totals(row, grand_total="11803.00", round_off="-0.54"), "TOTALS") == []


def test_a_large_round_off_hides_nothing() -> None:
    reason = only(totals(grand_total="12300.00", round_off="500.00"))
    assert (reason.outcome, reason.rule, reason.difference) == ("MISMATCH", "TOTALS", 500)


@pytest.mark.parametrize("subtotal", ["10000.00", "9000.00"], ids=["before it", "after it"])
@pytest.mark.parametrize("sign", ["", "-"])
def test_a_discount_on_the_whole_invoice(subtotal: str, sign: str) -> None:
    given: dict[str, Any] = {
        "subtotal": subtotal,
        "discount": f"{sign}1000.00",
        "tax_total": "1620",
        "igst": "1620",
    }
    assert totals(**given, grand_total="10620").outcome == "MATCHED"
    reason = only(totals(**given, grand_total="11620"))  # not taken off
    assert (reason.outcome, reason.rule, reason.difference) == ("MISMATCH", "TOTALS", 1000)


@pytest.mark.parametrize("subtotal", ["9750.00", "10000.00"], ids=["net", "gross"])
def test_the_sum_of_the_rows_discounts_is_not_taken_off_twice(subtotal: str) -> None:
    row = [billed("A", 100, "100.00", discount="250.00", amount="9750.00")]
    result = totals(row, subtotal=subtotal, discount="250.00", tax_total="1755", igst="1755",
                    grand_total="11505")  # fmt: skip
    assert result.outcome == "MATCHED"


# ---- EXTRA_CHARGE ----


@pytest.mark.parametrize("amount", ["0.50", "350.00"])
@pytest.mark.parametrize("inside", [False, True], ids=["below the subtotal", "in the subtotal"])
def test_a_charge_is_always_reviewed_however_small(amount: str, inside: bool) -> None:
    charge = Decimal(amount)
    tax = (10000 + charge) * 18 / 100
    result = totals(
        charges=[ChargeIn(description="Freight", amount=amount)],
        subtotal=10000 + (charge if inside else 0), tax_total=tax, igst=tax,
        grand_total=10000 + charge + tax,
    )  # fmt: skip
    reason = only(result)
    assert (reason.outcome, reason.rule, reason.line) == ("NEEDS_REVIEW", "EXTRA_CHARGE", None)
    assert reason.values == {"charge": "Freight", "amount": amount}
    assert "Freight" in reason.sentence


def test_a_charge_that_was_read_but_not_added_is_a_mismatch_too() -> None:
    result = totals(charges=[ChargeIn(description="Freight", amount="350.00")])
    assert {r[1] for r in found(result)} == {"EXTRA_CHARGE"} | {"TOTALS"}
    assert result.outcome == "MISMATCH"


# ---- A missing or uncertain number never counts as 0 ----


@pytest.mark.parametrize(
    ("changes", "rule", "words"),
    [
        ({"unsure": ["discount"]}, "TOTALS", "discount"),
        ({"unsure": ["round_off"]}, "TOTALS", "round off"),
        ({"unsure": ["igst"]}, "TOTALS", "igst"),
        ({"unsure": ["igst_rate"]}, "GST_RATE", "igst rate"),
        ({"unsure": ["place_of_supply"]}, "GST_HEAD", "place of supply"),
        ({"grand_total": None}, "TOTALS", "grand total"),
        ({"subtotal": None}, "TOTALS", "subtotal"),
        ({"tax_total": None, "igst": None}, "TOTALS", "tax total"),
        ({"charges": [ChargeIn(description="Freight", amount=None)]}, "TOTALS", "charge"),
    ],
)
def test_the_check_says_which_number_it_needs(
    changes: dict[str, Any], rule: str, words: str
) -> None:
    result = totals(**changes)
    assert result.outcome == "NEEDS_REVIEW"
    assert rule in result.not_checked
    [reason] = [r for r in result.reasons if r.rule == rule]
    assert (reason.code, words in reason.sentence.casefold()) == ("value_needed", True)


@pytest.mark.parametrize(
    ("changes", "rule"),
    [
        ({"unsure": ["discount"]}, "LINE_ARITHMETIC"),
        ({"unsure": ["tax_rate"]}, "GST_RATE"),
        ({"unsure": ["unit"]}, "UNIT"),
        ({"unit": None}, "UNIT"),
        ({"amount": None}, "LINE_ARITHMETIC"),
    ],
)
def test_the_same_for_a_row(changes: dict[str, Any], rule: str) -> None:
    good = printed(ONE)
    result = run(lines=[billed("A", 100, "100.00", **changes)], printed=good)
    assert result.outcome == "NEEDS_REVIEW"
    assert (rule, "value_needed", 1) in [(r.rule, r.code, r.line) for r in result.reasons]


def test_what_the_trust_gate_already_names_is_not_said_twice() -> None:
    reason = only(totals(unchecked=["grand_total"]))
    assert reason.rule == "TRUST_GATE"
    assert reason.sentence == (
        "Grand total on invoice INV-1 must be checked by a person."
        " Until then Mizan can't check: totals, possible duplicates."
    )
    row = billed("A", 100, "100.00", unchecked=["amount"])
    reason = only(totals([row]))
    assert reason.rule == "TRUST_GATE"
    assert reason.sentence.endswith("can't check: quantity times price on each line, totals.")


# ---- GST ----

INSIDE: dict[str, Any] = {"vendor_gstin": "03ZQACK0000A1ZC"}  # Punjab, as the buyer
HALVES: dict[str, Any] = {
    "igst": None, "igst_rate": None, "cgst": "900", "sgst": "900", "cgst_rate": "9",
    "sgst_rate": "9",
}  # fmt: skip


@pytest.mark.parametrize(
    ("changes", "is_right"),
    [
        ({}, True),
        ({**INSIDE, **HALVES}, True),
        (INSIDE, False),  # TAX-07
        (HALVES, False),
        ({**INSIDE, **HALVES, "place_of_supply": None}, True),  # then the buyer's GSTIN says it
        ({**INSIDE, **HALVES, "place_of_supply": "07"}, False),
    ],
)
def test_the_kind_of_gst(changes: dict[str, Any], is_right: bool) -> None:
    result = totals(**changes)
    assert found(result) == ([] if is_right else [("NEEDS_REVIEW", "GST_HEAD", None)])
    if not is_right:
        assert result.reasons[0].code == "wrong_tax_head"


@pytest.mark.parametrize(
    ("changes", "words"),
    [
        ({"vendor_gstin": None}, "vendor gstin"),
        ({"place_of_supply": None, "buyer_gstin": None}, "buyer gstin"),
        ({"igst": None, "igst_rate": None}, "cgst, igst, sgst"),
    ],
)
def test_the_kind_of_gst_is_never_guessed(changes: dict[str, Any], words: str) -> None:
    result = totals(**changes)
    [reason] = [r for r in result.reasons if r.rule == "GST_HEAD"]
    assert (reason.outcome, reason.code) == ("NEEDS_REVIEW", "value_needed")
    assert words in reason.sentence.casefold()
    assert "GST_HEAD" in result.not_checked


def test_a_line_with_another_rate_than_the_total() -> None:  # TAX-08
    result = totals([billed("A", 100, "100.00", tax_rate="5")])
    assert found(result) == [("NEEDS_REVIEW", "GST_RATE", 1)]
    assert result.reasons[0].code == "tax_rate_mismatch"


@pytest.mark.parametrize("rate", ["17", "12", "28"])
def test_a_rate_that_does_not_exist_now(rate: str) -> None:  # TAX-12
    tax = Decimal(rate) * 100
    result = totals([billed("A", 100, "100.00", tax_rate=rate)], igst_rate=rate, igst=tax,
                    tax_total=tax, grand_total=10000 + tax)  # fmt: skip
    assert found(result) == [("NEEDS_REVIEW", "GST_RATE", None)]
    assert f"{rate}%" in result.reasons[0].sentence


# ---- GST_RATE against the order ----


def at_rate(rate: str, on_order: str | None = "18", **order_line: Any) -> Result:
    """Everything on the invoice agrees with this rate."""
    tax = Decimal(rate) * 100
    on = order(ordered("A", 100, "100.00", tax_rate=on_order, **order_line))
    return totals([billed("A", 100, "100.00", tax_rate=rate)], igst_rate=rate, igst=tax,
                  tax_total=tax, grand_total=10000 + tax, order=on)  # fmt: skip


@pytest.mark.parametrize(
    ("rate", "difference", "words"),
    [("40", 2200, "₹2,200.00 more"), ("5", 1300, "₹1,300.00 less")],
)
def test_a_rate_that_adds_up_but_is_not_the_orders(rate: str, difference: int, words: str) -> None:
    reason = only(at_rate(rate))
    assert (reason.outcome, reason.rule, reason.code, reason.line, reason.difference) == (
        "NEEDS_REVIEW", "GST_RATE", "tax_rate_not_ordered", 1, difference,
    )  # fmt: skip
    assert f"{rate}%" in reason.sentence and "18%" in reason.sentence and words in reason.sentence
    assert reason.values == {"invoice": rate, "order": "18"}


def test_the_rate_of_the_whole_invoice_is_compared_if_the_rows_have_none() -> None:
    row = [billed("A", 100, "100.00", tax_rate=None)]
    on = order(ordered("A", 100, "100.00", tax_rate="5"))
    assert found(totals(row, order=on)) == [("NEEDS_REVIEW", "GST_RATE", 1)]
    assert totals(row, order=order(ordered("A", 100, "100.00", tax_rate="18.00"))).outcome == (
        "MATCHED"
    )


def test_a_rate_that_the_order_does_not_print_stops_nothing() -> None:
    assert at_rate("40", None).outcome == "MATCHED"


def test_an_uncertain_rate_on_the_order_is_named() -> None:
    for value in (None, "18"):
        reason = only(at_rate("18", value, unsure=["tax_rate"]))
        assert (reason.outcome, reason.rule, reason.code, reason.line) == (
            "NEEDS_REVIEW", "GST_RATE", "value_needed", 1,
        )  # fmt: skip
        assert "tax rate on order PO-1" in reason.sentence


def test_without_a_certain_amount_the_rates_are_still_compared() -> None:
    row = [billed("A", 100, "100.00", tax_rate="40", unchecked=["amount"])]
    on = order(ordered("A", 100, "100.00", tax_rate="18"))
    [reason] = [r for r in totals(row, order=on).reasons if r.code == "tax_rate_not_ordered"]
    assert reason.difference is None and "₹" not in reason.sentence


# ---- BUYER ----

OUR_COMPANY, OTHER_COMPANY = "03ZQXCN0000K1Z1", "03ZQACK0000A1ZC"


def for_buyer(ours: str | None, on_order: str | None = OUR_COMPANY, **more: Any) -> Result:
    unsure = more.pop("on_order_unsure", [])
    on = order(ordered("A", 100, "100.00"), buyer_gstin=on_order, unsure=unsure)
    return totals(buyer_gstin=ours, order=on, **more)


def test_an_invoice_for_another_company() -> None:
    reason = only(for_buyer(OTHER_COMPANY))
    assert (reason.outcome, reason.rule, reason.code) == (
        "NEEDS_REVIEW", "BUYER", "another_buyer",
    )  # fmt: skip
    assert "another company" in reason.sentence
    assert reason.values == {"invoice": OTHER_COMPANY, "order": OUR_COMPANY}


def test_another_state_of_the_same_company_is_fine() -> None:
    assert for_buyer("27ZQXCN0000K1Z1").outcome == "MATCHED"


def test_a_buyer_that_the_order_does_not_print_stops_nothing() -> None:
    result = for_buyer(OTHER_COMPANY, None)
    assert result.outcome == "MATCHED"
    assert "BUYER" in result.not_checked


@pytest.mark.parametrize(
    ("given", "where"),
    [
        ({"ours": OUR_COMPANY, "unsure": ["buyer_gstin"]}, "the invoice"),
        ({"ours": None}, "the invoice"),  # the order names one, so its absence is no agreement
        ({"ours": OUR_COMPANY, "on_order_unsure": ["buyer_gstin"]}, "order PO-1"),
        ({"ours": OUR_COMPANY, "on_order": None, "on_order_unsure": ["buyer_gstin"]}, "order PO-1"),
    ],
)
def test_an_uncertain_buyer_is_named(given: dict[str, Any], where: str) -> None:
    reason = only(for_buyer(**given))
    assert (reason.outcome, reason.rule, reason.code) == ("NEEDS_REVIEW", "BUYER", "value_needed")
    assert f"Buyer GSTIN on {where}" in reason.sentence


def test_rates_printed_only_in_the_rows_or_only_at_the_total() -> None:
    assert totals(igst_rate=None).outcome == "MATCHED"
    assert totals([billed("A", 100, "100.00", tax_rate=None)]).outcome == "MATCHED"
    result = totals([billed("A", 100, "100.00", tax_rate=None)], igst_rate=None)
    assert found(result) == [("NEEDS_REVIEW", "GST_RATE", None)]


def test_a_rate_that_is_missing_on_one_row() -> None:
    rows = [billed("A", 60, "100.00"), billed("B", 10, "50.00", 2, tax_rate=None)]
    result = run(lines=rows, order=order(ordered("A", 60, "100"), ordered("B", 10, "50", 2)))
    assert ("NEEDS_REVIEW", "GST_RATE", 2) in found(result)


def test_cgst_and_sgst_with_different_rates() -> None:
    result = totals(**INSIDE, **{**HALVES, "cgst_rate": "10", "sgst_rate": "8"})
    assert ("NEEDS_REVIEW", "GST_RATE", None) in found(result)


def test_two_rates_without_one_for_the_whole_invoice() -> None:
    rows = [billed("A", 100, "100.00"), billed("B", 10, "50.00", 2, tax_rate="5")]
    given: dict[str, Any] = {"igst_rate": None, "tax_total": "1825", "igst": "1825"}
    assert "TOTALS" not in {r.rule for r in totals(rows, **given, grand_total="12325").reasons}
    result = totals(rows, **given, discount="100", grand_total="12225")
    [reason] = [r for r in result.reasons if r.rule == "TOTALS"]
    assert reason.outcome == "NEEDS_REVIEW"  # which row the discount belongs to isn't guessed


@pytest.mark.parametrize("gstin", ["06ZQDCU0000D1ZM", "nonsense"])
def test_a_gstin_with_a_wrong_check_digit(gstin: str) -> None:
    assert ("NEEDS_REVIEW", "GSTIN_VALID", None) in found(totals(vendor_gstin=gstin))


def test_a_gstin_whose_first_two_digits_are_no_state() -> None:
    from generators.gstin import check_digit

    first = "55ZQDCU0000D1Z"
    result = totals(vendor_gstin=first + check_digit(first))
    assert found(result) == [("NEEDS_REVIEW", "GSTIN_VALID", None)]
    assert "55" in result.reasons[0].sentence


# ---- CURRENCY and UNIT ----


def test_another_currency() -> None:
    result = run(currency="USD")
    assert ("MISMATCH", "CURRENCY", None) in found(result)


@pytest.mark.parametrize("side", ["invoice", "order"])
def test_an_unknown_currency(side: str) -> None:
    changes: dict[str, Any] = (
        {"currency": None} if side == "invoice"
        else {"order": order(ordered("A", 100, "100.00"), currency=None)}
    )  # fmt: skip
    reason = only(run(**changes))
    assert (reason.outcome, reason.rule, reason.code) == (
        "NEEDS_REVIEW", "CURRENCY", "value_needed",
    )  # fmt: skip
    assert side in reason.sentence


@pytest.mark.parametrize(
    ("unit", "expected"),
    [("NOS", []), ("nos.", []), ("BOX", [("NEEDS_REVIEW", "UNIT", 1)])],
)
def test_units_are_compared_and_never_converted(unit: str, expected: list[Any]) -> None:
    assert found(totals([billed("A", 100, "100.00", unit=unit)])) == expected


def test_without_an_order_the_sums_are_still_checked() -> None:
    bad = printed(ONE, grand_total="11810")
    result = run(order=None, receipts=[], printed=bad)
    assert found(result) == [
        ("HOLD", "awaiting_classification", None), ("MISMATCH", "TOTALS", None),
    ]  # fmt: skip
    assert {"CURRENCY", "UNIT"} <= set(result.not_checked)
