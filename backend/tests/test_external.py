"""The one way to call an outside service, and what a call may cost."""

from decimal import Decimal
from typing import Any

import anthropic
import httpx2
import pytest

from mizan import llm, prices
from mizan.external import CallFailed, Outcome, call_external
from mizan.jobs import TransientError
from mizan.llm import AnthropicProvider, Image, LLMRequest, Text
from mizan.logging import configure_logging

REQUEST = LLMRequest(
    model="claude-haiku-5-5", effort="low", system="s", content=[Text("page")], schema={},
    max_tokens=4000,
)  # fmt: skip


def attempt(call: Any, fault: str | None = None) -> tuple[Any, list[Outcome[Any]]]:
    outcomes: list[Outcome[Any]] = []
    try:
        result = call_external(
            "llm", "extraction", call, finish=outcomes.append, unavailable="ai_unavailable",
            fault=fault, bad_output=lambda: "nonsense",
        )  # fmt: skip
    except Exception as exc:
        return exc, outcomes
    return result, outcomes


def failing(kind: str, billed: bool = False) -> Any:
    def call() -> None:
        raise CallFailed(kind, billed=billed)

    return call


def test_one_attempt_that_works() -> None:
    result, [outcome] = attempt(lambda: "answer")
    assert result == "answer"
    assert (outcome.status, outcome.result, outcome.billed) == ("ok", "answer", True)
    assert outcome.latency_ms >= 0


@pytest.mark.parametrize("kind", ["timeout", "connection", "rate_limited", "server_error"])
def test_failures_that_may_pass_are_retried_by_the_queue(kind: str) -> None:
    error, [outcome] = attempt(failing(kind, billed=kind == "timeout"))
    assert isinstance(error, TransientError) and error.reason == "ai_unavailable"
    assert (outcome.status, outcome.billed) == (kind, kind == "timeout")


@pytest.mark.parametrize("kind", ["not_authorised", "bad_request", "daily_limit"])
def test_other_failures_are_final(kind: str) -> None:
    error, [outcome] = attempt(failing(kind))
    assert isinstance(error, CallFailed) and error.kind == kind
    assert outcome.status == kind


def test_a_bug_is_recorded_too_and_may_have_been_billed() -> None:
    def bug() -> None:
        raise KeyError("secret text")

    error, [outcome] = attempt(bug)
    assert isinstance(error, KeyError)
    assert (outcome.status, outcome.billed) == ("error", True)


@pytest.mark.parametrize(
    ("fault", "kind"),
    [("llm:timeout", "timeout"), ("llm:429", "rate_limited"), ("llm:500", "server_error")],
)
def test_a_planned_fault_never_calls_the_service(fault: str, kind: str) -> None:
    called = []
    error, [outcome] = attempt(lambda: called.append(1), fault)
    assert isinstance(error, TransientError)
    assert (outcome.status, outcome.billed, called) == (kind, False, [])


def test_planned_bad_output_and_other_services() -> None:
    result, [outcome] = attempt(lambda: "answer", "llm:bad_output")
    assert (result, outcome.billed) == ("nonsense", False)
    assert attempt(lambda: "answer", "sheets:429")[0] == "answer"


def test_the_log_line_has_no_content(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("DEBUG")
    attempt(lambda: "secret text")
    attempt(failing("timeout"))
    out = capsys.readouterr().out
    assert out.count("external_call") == 2 and "secret" not in out


# ---- The provider ----


def provider(answer: Any) -> tuple[AnthropicProvider, list[Any]]:
    seen: list[Any] = []

    def respond(request: httpx2.Request) -> httpx2.Response:
        import json

        seen.append((request, json.loads(request.content)))
        if isinstance(answer, Exception):
            raise answer
        return answer  # type: ignore[no-any-return]

    client = anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(respond))
    return AnthropicProvider("test-key", http_client=client), seen


def message(**changes: Any) -> httpx2.Response:
    body = {
        "id": "msg_1", "type": "message", "role": "assistant", "model": "claude-haiku-5-5",
        "content": [{"type": "thinking", "thinking": "", "signature": "x"},
                    {"type": "text", "text": '{"a": 1}'}],
        "stop_reason": "end_turn", "stop_sequence": None,
        "usage": {"input_tokens": 10, "output_tokens": 20, "cache_read_input_tokens": 5},
        **changes,
    }  # fmt: skip
    return httpx2.Response(200, json=body)


def test_what_is_sent_and_what_comes_back() -> None:
    model, seen = provider(message())
    png = b"\x89PNG\r\n\x1a\n" + b"\0\0\0\rIHDR" + (1240).to_bytes(4) + (1754).to_bytes(4) + b"IEND"
    schema = {"type": "object"}
    request = LLMRequest(
        "claude-haiku-5-5", "low", "rules", [Text("Page 1"), Image(png)], schema, 4000
    )
    result = model.generate_structured(request)
    assert (result.text, result.stop_reason) == ('{"a": 1}', "end_turn")
    assert (result.input_tokens, result.output_tokens) == (15, 20)
    [(_, body)] = seen
    assert body["output_config"] == {
        "effort": "low", "format": {"type": "json_schema", "schema": schema},
    }  # fmt: skip
    assert {"temperature", "top_p", "top_k", "tools"}.isdisjoint(body)
    assert [part["type"] for part in body["messages"][0]["content"]] == ["text", "image"]


@pytest.mark.parametrize(
    ("status", "kind"),
    [(400, "bad_request"), (401, "not_authorised"), (403, "not_authorised"),
     (404, "not_authorised"), (429, "rate_limited"), (500, "server_error"),
     (529, "server_error"), (408, "timeout"), (504, "timeout")],
)  # fmt: skip
def test_errors_have_our_names_and_the_sdk_never_retries(status: int, kind: str) -> None:
    model, seen = provider(httpx2.Response(status, json={"error": {"message": "secret"}}))
    with pytest.raises(CallFailed) as error:
        model.generate_structured(REQUEST)
    assert error.value.kind == kind
    assert error.value.billed == (kind == "timeout")
    assert "secret" not in str(error.value)
    assert len(seen) == 1


@pytest.mark.parametrize(
    ("exc", "kind", "billed"),
    [(httpx2.ReadTimeout("x"), "timeout", True), (httpx2.ConnectError("x"), "connection", False),
     (httpx2.ConnectTimeout("x"), "timeout", False), (httpx2.ReadError("x"), "connection", True)],
)  # fmt: skip
def test_no_answer_may_still_be_billed_if_the_request_was_sent(
    exc: Exception, kind: str, billed: bool
) -> None:
    model, _ = provider(exc)
    with pytest.raises(CallFailed) as error:
        model.generate_structured(REQUEST)
    assert (error.value.kind, error.value.billed) == (kind, billed)


# ---- Cost ----


def test_cost_is_exact_and_uses_the_price_of_long_prompts() -> None:
    million = 1_000_000
    assert prices.cost("claude-sonnet-5-6", million, million) == Decimal("12")
    assert prices.cost("claude-haiku-5-5", 100_000, 10_000) == Decimal("0.015")
    assert prices.cost("claude-haiku-5-5", 100_001, 10_000) == Decimal("0.0750005")


def test_the_worst_case_covers_the_whole_output_and_the_images() -> None:
    size = (1240).to_bytes(4) + (1754).to_bytes(4)
    png = b"\x89PNG\r\n\x1a\n" + b"\0\0\0\rIHDR" + size + b"IEND"
    without = llm.worst_cost(REQUEST)
    assert without > prices.cost("claude-haiku-5-5", 0, 4000)
    picture = LLMRequest(
        REQUEST.model, "low", "s", [Text("page"), Image(png)], {}, REQUEST.max_tokens
    )
    assert llm.worst_cost(picture) - without == prices.cost("claude-haiku-5-5", 45 * 63, 0)
