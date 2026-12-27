"""JSON logs with identifiers masked, and document text and secrets dropped (rule S12).

Everything passes through here, including logs written by third-party libraries.
"""

import logging
import re
import sys
from collections.abc import Mapping
from datetime import date, datetime
from decimal import Decimal
from types import TracebackType
from typing import Any
from uuid import UUID

import psycopg
import structlog
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError
from structlog.typing import EventDict, Processor, WrappedLogger

REDACTED = "[REDACTED]"
MAX_MESSAGE = 200

# Set by our own code, so they can't contain user data. Masking could corrupt them.
_SAFE_KEYS = frozenset({"request_id", "timestamp", "level"})

# Fields dropped whole: free text from documents, and credentials.
_DROPPED_KEYS = frozenset(
    {
        "text", "evidence", "body", "content", "prompt", "completion",
        "password", "secret", "token", "authorization", "cookie", "set-cookie",
        "secret_key", "api_key", "database_url",
    }
)  # fmt: skip
_DROPPED_SUFFIXES = ("_text", "_password", "_secret", "_token", "_api_key", "_database_url")

# Order matters: a GSTIN contains a PAN. (?<!..) and (?!..) mean "not inside a longer word".
_START, _END = r"(?<![A-Za-z0-9])", r"(?![A-Za-z0-9])"
_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(_START + r"\d{2}[A-Z]{5}\d{4}[A-Z][0-9A-Z]Z[0-9A-Z]" + _END, re.IGNORECASE),
        "[GSTIN]",
    ),
    (re.compile(_START + r"[A-Z]{5}\d{4}[A-Z]" + _END, re.IGNORECASE), "[PAN]"),
    (re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "[EMAIL]"),
    (re.compile(_START + r"\+\d(?:[\s-]?\d){7,13}" + _END), "[PHONE]"),  # international
    (re.compile(_START + r"(?:91[\s-]?|0)?[6-9](?:[\s-]?\d){9}" + _END), "[PHONE]"),  # mobile
    (re.compile(_START + r"0\d{2,4}[\s-]?\d{6,8}" + _END), "[PHONE]"),  # landline
)


def mask_text(value: str) -> str:
    for pattern, placeholder in _PATTERNS:
        value = pattern.sub(placeholder, value)
    return value


def _database_message(exc: SQLAlchemyError | psycopg.Error) -> str:
    """Only the error code and constraint name: Postgres quotes row values in the rest."""
    cause = getattr(exc, "orig", None) if isinstance(exc, SQLAlchemyError) else exc
    message = "database error"
    if isinstance(cause, psycopg.Error) and cause.sqlstate:
        message += f" {cause.sqlstate}"
        if cause.diag.constraint_name:
            message += f" ({cause.diag.constraint_name})"
    return message


def safe_message(exc: BaseException) -> str:
    """An exception's message, masked and cut short."""
    if isinstance(exc, ValidationError):  # its normal message quotes the rejected input
        problems = (
            f"{'.'.join(map(str, e['loc']))} ({e['type']})"
            for e in exc.errors(include_input=False, include_context=False, include_url=False)
        )
        message = "invalid fields: " + ", ".join(problems)
    elif isinstance(exc, SQLAlchemyError | psycopg.Error):
        message = _database_message(exc)
    else:
        message = str(exc)
    # Mask before cutting, so an identifier at the cut can't survive as an unmasked half.
    message = mask_text(message[:10_000])
    return message if len(message) <= MAX_MESSAGE else message[:MAX_MESSAGE] + "…"


def _is_dropped(key: str) -> bool:
    key = key.lower()
    return key in _DROPPED_KEYS or key.endswith(_DROPPED_SUFFIXES)


def mask_data(value: Any) -> Any:
    """Mask identifiers and drop document text and secrets, at any depth."""
    if value is None or isinstance(value, bool | float):
        return value
    if isinstance(value, str):
        return mask_text(value)
    if isinstance(value, int):
        masked = mask_text(str(value))
        return value if masked == str(value) else masked
    if isinstance(value, Decimal | UUID | datetime | date):
        return str(value)
    if isinstance(value, Mapping):
        return {
            mask_text(str(k)): REDACTED if _is_dropped(str(k)) else mask_data(v)
            for k, v in value.items()
        }
    if isinstance(value, list | tuple | set | frozenset):
        return [mask_data(v) for v in value]
    if isinstance(value, BaseException):
        return f"{type(value).__name__}: {safe_message(value)}"
    # Unknown objects may print anything, so log only their type.
    return f"<{type(value).__name__}>"


def _mask(_: WrappedLogger, __: str, event_dict: EventDict) -> EventDict:
    safe = {k: v for k, v in event_dict.items() if k in _SAFE_KEYS}
    rest = {k: v for k, v in event_dict.items() if k not in _SAFE_KEYS}
    return {**mask_data(rest), **safe}


def stack_of(traceback: TracebackType | None) -> list[str]:
    """Where an error happened, as 'file.py:line function', innermost last."""
    frames = []
    while traceback is not None:
        code = traceback.tb_frame.f_code
        filename = re.split(r"[\\/]", code.co_filename)[-1]
        frames.append(f"{filename}:{traceback.tb_lineno} {code.co_name}")
        traceback = traceback.tb_next
    return frames


def _describe_exception(_: WrappedLogger, __: str, event_dict: EventDict) -> EventDict:
    """Replace a full traceback with its type, safe message and code locations."""
    exc_info = event_dict.pop("exc_info", None)
    record = event_dict.get("_record")
    if not exc_info and record is not None:
        exc_info = record.exc_info
    if exc_info is True:
        exc_info = sys.exc_info()
    exc = exc_info[1] if isinstance(exc_info, tuple) else exc_info
    if isinstance(exc, BaseException):
        event_dict["exception"] = {
            "type": type(exc).__name__,
            "message": safe_message(exc),
            "stack": stack_of(exc.__traceback__)[-15:],
        }
    return event_dict


class _StdoutHandler(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        try:
            print(self.format(record), file=sys.stdout, flush=True)
        except Exception:
            # The default handler would print the raw record, unmasked.
            print('{"event": "log_failed", "level": "error"}', file=sys.stderr, flush=True)


def configure_logging(level: str) -> None:
    shared: list[Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        _describe_exception,
    ]
    structlog.configure(
        processors=[*shared, structlog.stdlib.ProcessorFormatter.wrap_for_formatter],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
    )
    handler = _StdoutHandler()
    handler.setFormatter(
        structlog.stdlib.ProcessorFormatter(
            foreign_pre_chain=shared,
            processors=[
                structlog.stdlib.ProcessorFormatter.remove_processors_meta,
                _mask,
                structlog.processors.JSONRenderer(),
            ],
        )
    )
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        library = logging.getLogger(name)
        library.handlers = []
        library.propagate = True
    # These log full URLs, which can carry data. We write our own request log instead.
    for name in (
        "uvicorn.access",
        "httpx",
        "httpcore",
        "httpx2",
        "httpcore2",
        "anthropic",
        "google_genai",
    ):
        logging.getLogger(name).setLevel(logging.WARNING)
