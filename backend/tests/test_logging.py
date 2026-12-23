"""Safety rule S12: logs never contain document text or unmasked identifiers."""

import json
import logging
from decimal import Decimal
from uuid import UUID

import pytest
import structlog
from pydantic import BaseModel, ValidationError

from mizan.logging import configure_logging

# Made-up identifiers in valid formats.
GSTIN = "03ABCDE1234F1Z5"
PAN = "ABCDE1234F"
EMAIL = "accounts@example-supplier.test"


@pytest.fixture(autouse=True)
def _logging() -> None:
    configure_logging("INFO")


def last_line(capsys: pytest.CaptureFixture[str]) -> dict[str, object]:
    line: dict[str, object] = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    return line


@pytest.mark.parametrize(
    ("value", "placeholder"),
    [
        (GSTIN, "[GSTIN]"),
        (GSTIN.lower(), "[GSTIN]"),
        (f"file_{GSTIN}_scan.pdf", "[GSTIN]"),
        (PAN, "[PAN]"),
        (EMAIL, "[EMAIL]"),
        ("9876543210", "[PHONE]"),
        ("+91 98765 43210", "[PHONE]"),
        ("+91-987-654-3210", "[PHONE]"),
        ("0161-2345678", "[PHONE]"),
        ("+44 20 7946 0958", "[PHONE]"),
    ],
)
def test_identifiers_are_masked_everywhere(
    capsys: pytest.CaptureFixture[str], value: str, placeholder: str
) -> None:
    structlog.get_logger().info(
        f"seen {value} here", field=value, nested={"list": [value], value: "key"}
    )
    out = capsys.readouterr().out
    assert value not in out
    assert out.count(placeholder) == 4


def test_phone_number_logged_as_an_integer_is_masked(capsys: pytest.CaptureFixture[str]) -> None:
    structlog.get_logger().info("contact", value=9876543210)
    assert last_line(capsys)["value"] == "[PHONE]"


def test_ordinary_values_are_kept(capsys: pytest.CaptureFixture[str]) -> None:
    structlog.get_logger().info(
        "matched",
        invoice_no="INV-2026-0042",
        qty=450,
        amount=Decimal("60000.00"),
        ok=True,
        none=None,
        id=UUID("6f1c2a34-5b6d-4e7f-8a9b-0c1d2e3f4a5b"),
    )
    line = last_line(capsys)
    assert line["invoice_no"] == "INV-2026-0042"
    assert line["qty"] == 450
    assert line["amount"] == "60000.00"
    assert line["ok"] is True
    assert line["none"] is None
    assert line["id"] == "6f1c2a34-5b6d-4e7f-8a9b-0c1d2e3f4a5b"
    assert line["level"] == "info"
    assert "timestamp" in line


@pytest.mark.parametrize(
    "key",
    ["text", "ocr_text", "evidence", "body", "prompt", "password", "Authorization", "access_token"],
)
def test_document_text_and_secrets_are_dropped(
    capsys: pytest.CaptureFixture[str], key: str
) -> None:
    structlog.get_logger().info("event", data={key: "Steel bolts 500 pcs"})
    assert last_line(capsys)["data"] == {key: "[REDACTED]"}


def log_exception(exc: Exception) -> None:
    try:
        raise exc
    except Exception:
        structlog.get_logger().exception("failed")


def logged_message(capsys: pytest.CaptureFixture[str]) -> str:
    exception = last_line(capsys)["exception"]
    assert isinstance(exception, dict)
    return str(exception["message"])


def test_exception_message_is_logged_with_identifiers_masked(
    capsys: pytest.CaptureFixture[str],
) -> None:
    log_exception(ValueError(f"no vendor for {GSTIN}, {EMAIL}, +91 98765 43210"))
    assert logged_message(capsys) == "no vendor for [GSTIN], [EMAIL], [PHONE]"


def test_long_exception_message_is_cut_to_200_characters(
    capsys: pytest.CaptureFixture[str],
) -> None:
    log_exception(ValueError("a" * 5000))
    assert logged_message(capsys) == "a" * 200 + "…"


def test_identifier_at_the_cut_is_masked_not_split(capsys: pytest.CaptureFixture[str]) -> None:
    log_exception(ValueError("a" * 190 + " " + GSTIN + " tail"))
    message = logged_message(capsys)
    assert GSTIN[:6] not in message
    assert "[GSTIN]" in message


def test_validation_error_message_does_not_quote_the_input(
    capsys: pytest.CaptureFixture[str],
) -> None:
    class Line(BaseModel):
        qty: int

    with pytest.raises(ValidationError) as error:
        Line.model_validate({"qty": "Steel bolts 500 pcs"})
    log_exception(error.value)
    assert logged_message(capsys) == "invalid fields: qty (int_parsing)"


def test_exceptions_from_our_code_and_libraries_look_the_same(
    capsys: pytest.CaptureFixture[str],
) -> None:
    try:
        raise ValueError(f"bad value {EMAIL}")
    except ValueError as exc:
        structlog.get_logger().exception("failed", cause=exc)
        logging.getLogger("some.library").exception("library failed")
    out = capsys.readouterr().out
    assert EMAIL not in out
    lines = [json.loads(line) for line in out.strip().splitlines()]
    assert len(lines) == 2
    for line in lines:
        assert line["exception"]["type"] == "ValueError"
        assert line["exception"]["message"] == "bad value [EMAIL]"
        assert "test_logging.py" in line["exception"]["stack"][-1]
    assert lines[0]["cause"] == "ValueError: bad value [EMAIL]"


def test_standard_library_logs_are_json_and_masked(capsys: pytest.CaptureFixture[str]) -> None:
    logging.getLogger("uvicorn.error").warning("mail from %s", EMAIL)
    line = last_line(capsys)
    assert line["event"] == "mail from [EMAIL]"
    assert line["level"] == "warning"
