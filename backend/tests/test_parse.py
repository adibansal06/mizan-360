"""Turning printed text into values. Never guess, never repair."""

import re
from decimal import Decimal

import pytest

from mizan.extraction import parse
from mizan.extraction.parse import Unreadable


def problem(kind: str, raw: str, dates: list[str] | None = None) -> str:
    with pytest.raises(Unreadable) as error:
        parse.to_value(kind, raw, dates or [])
    return error.value.code


@pytest.mark.parametrize(
    ("raw", "value"),
    [
        ("29,400.00", "29400.00"),
        ("₹ 1,58,887.00", "158887.00"),
        ("₹48,150.00", "48150.00"),
        ("Rs. 12,34,567.5", "1234567.5"),
        ("Rs 500/-", "500"),
        ("INR 1,234,567.00", "1234567.00"),  # Western grouping can't be misread
        ("1,234", "1234"),
        ("0.30", "0.30"),
        ("-0.30", "-0.30"),
        ("(-) 0.30", "-0.30"),
        ("134650.00", "134650.00"),
    ],
)
def test_money(raw: str, value: str) -> None:
    assert parse.to_value("money", raw) == value
    assert Decimal(value).is_finite()


@pytest.mark.parametrize(
    "raw",
    [
        "1.234,50",
        "1.234.567",
        "1,50",
        "1.234",
        "12,3456",
        "1,2,345",
        "1,23,45",
        "(500.00)",
        "1 234",
    ],
)
def test_money_that_can_be_read_in_two_ways_is_not_guessed(raw: str) -> None:
    assert problem("money", raw) == "ambiguous_amount"


@pytest.mark.parametrize(
    "raw", ["1O0.00", "l,234.00", "abc", "₹", "12.00 15.00", "1e5", "NaN", "٣"]
)
def test_text_that_is_not_an_amount(raw: str) -> None:
    assert problem("money", raw) == "invalid_amount"


@pytest.mark.parametrize(
    ("raw", "value"), [("120", "120"), ("2,500", "2500"), ("1.250", "1.250"), ("0.5", "0.5")]
)
def test_quantity(raw: str, value: str) -> None:
    assert parse.to_value("quantity", raw) == value


def test_a_unit_price_may_have_more_decimals() -> None:
    assert parse.to_value("price", "₹ 0.1250") == "0.1250"
    assert problem("price", "1.234,50") == "ambiguous_amount"


@pytest.mark.parametrize(("raw", "value"), [("18%", "18"), ("2.5 %", "2.5"), ("9", "9")])
def test_rate(raw: str, value: str) -> None:
    assert parse.to_value("rate", raw) == value


@pytest.mark.parametrize("raw", ["118%", "-5%", "x%"])
def test_a_rate_out_of_range(raw: str) -> None:
    assert problem("rate", raw) == "invalid_rate"


@pytest.mark.parametrize(
    ("raw", "value"),
    [
        ("2026-08-26", "2026-08-26"),
        ("16.10.2026", "2026-10-16"),
        ("16/10/26", "2026-10-16"),
        ("05-Oct-2026", "2026-10-05"),
        ("06 Jul 2026", "2026-07-06"),
        ("6 July, 2026", "2026-07-06"),
        ("Jul 6, 2026", "2026-07-06"),
        ("08/08/2026", "2026-08-08"),  # the same either way
    ],
)
def test_date(raw: str, value: str) -> None:
    assert parse.to_value("date", raw) == value


def test_a_date_that_can_be_read_in_two_ways_is_not_guessed() -> None:
    assert problem("date", "08/09/2026") == "ambiguous_date"
    assert problem("date", "08/09/2026", ["08/09/2026", "05-06-2026"]) == "ambiguous_date"
    assert problem("date", "08/09/2026", ["2026-09-25", "25 Sep 2026"]) == "ambiguous_date"


def test_another_date_on_the_document_can_settle_the_order() -> None:
    assert parse.to_value("date", "08/09/2026", ["08/09/2026", "25/09/2026"]) == "2026-09-08"
    assert parse.to_value("date", "08/09/2026", ["09/25/2026"]) == "2026-08-09"
    assert problem("date", "08/09/2026", ["25/09/2026", "09/25/2026"]) == "ambiguous_date"
    assert problem("date", "08/09/2026", ["25.09.2026"]) == "ambiguous_date"  # another style


@pytest.mark.parametrize("raw", ["31/02/2026", "2026-13-01", "Oct 2026", "tomorrow", "45 Oct 2026"])
def test_text_that_is_not_a_date(raw: str) -> None:
    assert problem("date", raw) == "invalid_date"


def test_a_month_first_date_is_read_only_when_it_can_only_be_that() -> None:
    assert parse.to_value("date", "09/25/2026") == "2026-09-25"


@pytest.mark.parametrize("raw", ["06ZQDCU0000D1ZN", "06zqdcu0000d1zn", "06 ZQDCU 0000 D1ZN"])
def test_gstin(raw: str) -> None:
    assert parse.to_value("gstin", raw) == "06ZQDCU0000D1ZN"


@pytest.mark.parametrize(
    "raw",
    [
        "06ZQDCU0000D1ZM",  # wrong check digit
        "O6ZQDCU0000D1ZN",  # a letter O: never repaired
        "06ZQDCU0000D1Z",
        "GSTIN",
    ],
)
def test_a_wrong_gstin_is_not_repaired(raw: str) -> None:
    assert problem("gstin", raw) == "invalid_gstin"


def test_other_kinds() -> None:
    assert parse.to_value("text", "  Udaharan \n Bearings ") == "Udaharan Bearings"
    assert parse.to_value("currency", "₹") == "INR"
    assert parse.to_value("currency", "Rs.") == "INR"
    assert parse.to_value("currency", "USD") == "USD"
    assert problem("currency", "money") == "unknown_currency"
    assert parse.to_value("place", "Punjab (03)") == "03"
    assert parse.to_value("place", "03-Punjab") == "03"
    assert problem("place", "Punjab") == "no_state_code"
    assert parse.to_value("supply", "Goods") == "goods"
    assert problem("supply", "Misc") == "unknown_supply"
    assert parse.to_value("unit", "Nos.") == "NOS"


def test_every_kind_gives_text_and_never_a_float() -> None:
    for kind in ("money", "price", "quantity", "rate"):
        value = parse.to_value(kind, "12")
        assert isinstance(value, str) and re.fullmatch(r"-?\d+(\.\d+)?", value)
