"""The one way to call an outside service (docs/ARCHITECTURE.md §2.6).

One attempt, with a time limit set by the caller's client. Trying again is the queue's work.
"""

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import TypeVar

import structlog

from mizan.jobs import TransientError

log = structlog.get_logger(__name__)

T = TypeVar("T")

MAY_PASS = frozenset({"timeout", "connection", "rate_limited", "server_error"})

# MIZAN_FAULT=service:fault. "bad_output" isn't here, because it is an answer, not a failure.
_FAULTS = {"timeout": "timeout", "429": "rate_limited", "500": "server_error"}


class CallFailed(Exception):
    """A failed call, in our own words. The service's message is left out: it can quote us."""

    def __init__(self, kind: str, *, billed: bool) -> None:
        super().__init__(kind)
        # One of MAY_PASS, or not_authorised, bad_request, daily_limit, and those of mizan.google.
        self.kind = kind
        self.billed = billed  # may the service charge for it all the same?


@dataclass(frozen=True)
class Outcome[T]:
    status: str  # ok, CallFailed.kind, or error for a fault of ours
    latency_ms: int
    billed: bool
    result: T | None = None


def call_external[T](
    service: str,
    operation: str,
    call: Callable[[], T],
    *,
    finish: Callable[[Outcome[T]], None],
    unavailable: str,
    fault: str | None = None,
    bad_output: Callable[[], T] | None = None,
) -> T:
    """`finish` records the attempt, whatever happened. `unavailable` is the reason the user sees
    if the service still fails on the queue's last attempt."""
    planned = fault.partition(":")[2] if fault and fault.startswith(f"{service}:") else None
    started = time.monotonic()

    def finished(status: str, *, billed: bool, result: T | None = None) -> None:
        latency_ms = round((time.monotonic() - started) * 1000)
        log.info(
            "external_call", service=service, operation=operation, status=status,
            latency_ms=latency_ms, planned_fault=planned,
        )  # fmt: skip
        finish(Outcome(status, latency_ms, billed, result))

    try:
        if planned in _FAULTS:
            raise CallFailed(_FAULTS[planned], billed=False)
        result = bad_output() if planned == "bad_output" and bad_output else call()
    except CallFailed as exc:
        finished(exc.kind, billed=exc.billed)
        if exc.kind in MAY_PASS:
            raise TransientError(unavailable) from None
        raise
    except Exception:
        finished("error", billed=True)
        raise
    finished("ok", billed=planned is None, result=result)
    return result
