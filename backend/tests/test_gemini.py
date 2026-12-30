"""The Gemini adapter. The real SDK, with the network replaced: no real call is ever made here."""

import json
from decimal import Decimal
from typing import Any

import httpx2
import pytest

from mizan import prices
from mizan.ai import ai_from
from mizan.config import AiSettings
from mizan.external import CallFailed
from mizan.extraction.answer import schema
from mizan.gemini import GeminiProvider
from mizan.llm import AnthropicProvider, Image, LLMRequest, Text, worst_cost
from mizan.logging import configure_logging

MODEL = "gemini-3.5-flash-lite"
SIZE = (1240).to_bytes(4) + (1754).to_bytes(4)
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 8 + SIZE
REQUEST = LLMRequest(
    model=MODEL, effort="low", system="rules", content=[Text("Page 1"), Image(PNG)],
    schema=schema("invoice"), max_tokens=4000,
)  # fmt: skip


def provider(answer: Any) -> tuple[GeminiProvider, list[httpx2.Request]]:
    seen: list[httpx2.Request] = []

    def respond(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        if isinstance(answer, Exception):
            raise answer
        return answer  # type: ignore[no-any-return]

    client = httpx2.Client(transport=httpx2.MockTransport(respond))
    return GeminiProvider("test-key", http_client=client), seen


def reply(finish: str = "STOP", **changes: Any) -> httpx2.Response:
    body = {
        "candidates": [
            {
                "content": {
                    "role": "model",
                    "parts": [
                        {"text": "hidden", "thought": True},
                        {"text": '{"a"'},
                        {"text": ":1}"},
                    ],
                },
                "finishReason": finish,
            }
        ],
        "usageMetadata": {
            "promptTokenCount": 10, "candidatesTokenCount": 20, "thoughtsTokenCount": 7,
            "totalTokenCount": 37,
        },
        **changes,
    }  # fmt: skip
    return httpx2.Response(200, json=body)


def refusal(status: int, *details: dict[str, Any], state: str = "X") -> httpx2.Response:
    error = {"code": status, "message": "secret", "status": state, "details": list(details)}
    return httpx2.Response(status, json={"error": error})


def quota(quota_id: str) -> dict[str, Any]:
    return {
        "@type": "type.googleapis.com/google.rpc.QuotaFailure",
        "violations": [{"quotaId": quota_id}],
    }


# ---- What is sent, and what comes back ----


def test_what_is_sent() -> None:
    model, seen = provider(reply())
    model.generate_structured(REQUEST)
    [request] = seen
    assert request.url.host == "generativelanguage.googleapis.com"
    assert request.url.path.endswith(f"/models/{MODEL}:generateContent")
    body = json.loads(request.content)
    assert body["systemInstruction"]["parts"] == [{"text": "rules"}]
    [message] = body["contents"]
    assert [sorted(part) for part in message["parts"]] == [["text"], ["inlineData"]]
    assert message["parts"][1]["inlineData"]["mime_type"] == "image/png"
    config = body["generationConfig"]
    assert config["maxOutputTokens"] == 4000
    assert config["responseMimeType"] == "application/json"
    assert config["thinkingConfig"]["thinking_level"] == "LOW"
    assert {"temperature", "topP", "topK"}.isdisjoint(config) and "tools" not in body


def test_the_schema_has_no_references_but_is_otherwise_the_same() -> None:
    """Google describes $ref only for schemas that contain themselves."""
    model, seen = provider(reply())
    model.generate_structured(REQUEST)
    sent = json.loads(seen[0].content)["generationConfig"]["responseJsonSchema"]
    assert "$ref" not in json.dumps(sent) and "$defs" not in sent
    ours = schema("invoice")
    assert sent["properties"]["grand_total"] == ours["$defs"]["value"]
    assert sent["properties"]["lines"] == ours["properties"]["lines"]
    assert (sent["required"], sent["additionalProperties"]) == (ours["required"], False)
    assert REQUEST.schema == ours  # not changed for the next provider


def test_what_comes_back_and_thinking_counts_as_output() -> None:
    result = provider(reply())[0].generate_structured(REQUEST)
    assert (result.text, result.stop_reason) == ('{"a":1}', "end_turn")
    assert (result.input_tokens, result.output_tokens) == (10, 27)


@pytest.mark.parametrize("finish", ["MAX_TOKENS", "SAFETY", "RECITATION", "SOMETHING_NEW"])
def test_an_answer_that_was_cut_off_or_blocked_is_never_a_complete_one(finish: str) -> None:
    result = provider(reply(finish))[0].generate_structured(REQUEST)
    assert result.stop_reason == finish.lower()
    assert result.output_tokens == 27  # still paid for


def test_a_blocked_question_has_no_answer() -> None:
    blocked = reply(candidates=[], promptFeedback={"blockReason": "SAFETY"})
    result = provider(blocked)[0].generate_structured(REQUEST)
    assert (result.text, result.stop_reason) == ("", "blocked")


def test_an_empty_answer_is_not_a_complete_one() -> None:
    result = provider(httpx2.Response(200, json={}))[0].generate_structured(REQUEST)
    assert (result.text, result.stop_reason) == ("", "blocked")


# ---- Failures ----


@pytest.mark.parametrize(
    ("answer", "kind", "billed"),
    [
        (refusal(400), "bad_request", False),
        (refusal(400, {"reason": "API_KEY_INVALID"}), "not_authorised", False),
        (refusal(401), "not_authorised", False),
        (refusal(403), "not_authorised", False),
        (refusal(404), "not_authorised", False),
        (refusal(429), "rate_limited", False),
        (refusal(429, quota("GenerateRequestsPerMinutePerProjectPerModel-FreeTier")),
         "rate_limited", False),
        (refusal(429, quota("GenerateRequestsPerDayPerProjectPerModel-FreeTier")),
         "daily_limit", False),
        (refusal(500), "server_error", False),
        (refusal(503), "server_error", False),
        (refusal(504), "timeout", True),
        (httpx2.Response(502, text="secret, not JSON"), "server_error", False),
        (httpx2.Response(200, text="secret, not JSON"), "server_error", True),
        (httpx2.ReadTimeout("secret"), "timeout", True),
        (httpx2.ConnectTimeout("secret"), "timeout", False),
        (httpx2.ConnectError("secret"), "connection", False),
        (httpx2.ReadError("secret"), "connection", True),
    ],
)  # fmt: skip
def test_failures_have_our_names_and_the_sdk_never_retries(
    answer: Any, kind: str, billed: bool, capsys: pytest.CaptureFixture[str]
) -> None:
    configure_logging("DEBUG")
    model, seen = provider(answer)
    with pytest.raises(CallFailed) as error:
        model.generate_structured(REQUEST)
    assert (error.value.kind, error.value.billed) == (kind, billed)
    assert "secret" not in str(error.value)
    assert error.value.__suppress_context__  # Google's message isn't shown as the cause either
    assert len(seen) == 1
    output = capsys.readouterr()
    assert "secret" not in output.out + output.err and "test-key" not in output.out + output.err


def test_it_has_a_time_limit() -> None:
    model, seen = provider(reply())
    model.generate_structured(REQUEST)
    limits = seen[0].extensions["timeout"]
    assert (limits["connect"], limits["read"]) == (5, 60)


# ---- The key ----


def test_no_other_google_setting_on_the_computer_is_used(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GOOGLE_API_KEY", "someone-elses-key")
    monkeypatch.setenv("GEMINI_API_KEY", "another-key")
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "true")
    monkeypatch.setenv("GOOGLE_GENAI_USE_ENTERPRISE", "true")
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "a-paid-project")
    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", "https://elsewhere.example")
    model, seen = provider(reply())
    model.generate_structured(REQUEST)
    [request] = seen
    assert request.headers["x-goog-api-key"] == "test-key"
    assert request.url.host == "generativelanguage.googleapis.com"
    assert "test-key" not in str(request.url) and "authorization" not in request.headers


def test_the_setting_chooses_the_provider() -> None:
    def chosen(**values: object) -> object:
        return ai_from(AiSettings(_env_file=None, **values)).provider  # type: ignore[arg-type]

    both = {"gemini_api_key": "g", "anthropic_api_key": "a"}
    assert isinstance(chosen(llm_provider="gemini", **both), GeminiProvider)
    assert isinstance(chosen(llm_provider="anthropic", **both), AnthropicProvider)
    assert chosen(llm_provider="gemini", anthropic_api_key="a") is None


# ---- Cost ----


def test_the_estimated_cost_uses_the_paid_price() -> None:
    assert prices.cost(MODEL, 1_000_000, 1_000_000) == Decimal("2.80")


def test_the_worst_case_covers_the_longer_schema_and_the_image() -> None:
    no_page = LLMRequest(MODEL, "low", "rules", [], schema("invoice"), 4000)
    image = LLMRequest(MODEL, "low", "rules", [Image(PNG[:16] + bytes(8))], no_page.schema, 4000)
    assert worst_cost(image) - worst_cost(no_page) >= prices.cost(MODEL, 1120, 0)
    small = LLMRequest(MODEL, "low", "rules", [], {}, 4000)
    referenced = len(json.dumps(no_page.schema)) // 2
    assert worst_cost(no_page) - worst_cost(small) > 2 * prices.cost(MODEL, referenced, 0)


@pytest.mark.parametrize("cached", [None, 8])
def test_cached_tokens_are_reported_if_google_says_so(cached: int | None) -> None:
    used = {"promptTokenCount": 10, "candidatesTokenCount": 20}
    if cached:
        used["cachedContentTokenCount"] = cached
    model, _ = provider(reply(usageMetadata=used))
    result = model.generate_structured(REQUEST)
    assert (result.input_tokens, result.cached_tokens) == (10, cached)
