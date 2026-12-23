"""Safety rule S12: logs never contain document text or unmasked identifiers."""

import json
import logging
from decimal import Decimal
from uuid import UUID

import pytest
import structlog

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


def test_exceptions_log_type_and_location_but_never_the_message(
    capsys: pytest.CaptureFixture[str],
) -> None:
    try:
        raise ValueError("could not parse: Steel bolts 500 pcs")
    except ValueError as exc:
        structlog.get_logger().exception("failed", cause=exc)
        logging.getLogger("some.library").exception("library failed")
    out = capsys.readouterr().out
    assert "Steel bolts" not in out
    lines = [json.loads(line) for line in out.strip().splitlines()]
    assert len(lines) == 2
    for line in lines:
        assert line["exception"]["type"] == "ValueError"
        assert "test_logging.py" in line["exception"]["stack"][-1]


def test_standard_library_logs_are_json_and_masked(capsys: pytest.CaptureFixture[str]) -> None:
    logging.getLogger("uvicorn.error").warning("mail from %s", EMAIL)
    line = last_line(capsys)
    assert line["event"] == "mail from [EMAIL]"
    assert line["level"] == "warning"
