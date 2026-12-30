"""Google Gemini as the AI and the embedding provider (docs/ARCHITECTURE.md F12). Slow to import,
so it is imported only when it is used.

On the free tier Google may use what is sent, and people may read it: made-up documents only.
"""

import json
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import httpx2
from google import genai
from google.genai import errors, types

from mizan import embeddings
from mizan.embeddings import EmbeddingRequest, EmbeddingResult
from mizan.external import CallFailed
from mizan.llm import TIMEOUT_SECONDS, LLMRequest, LLMResult, Text, without_references

_LEVELS = {
    "low": types.ThinkingLevel.LOW,
    "medium": types.ThinkingLevel.MEDIUM,
    "high": types.ThinkingLevel.HIGH,
}


def _client(
    api_key: str, seconds: int, http_client: httpx2.Client | None, api_version: str
) -> genai.Client:
    http = http_client or httpx2.Client()
    http.event_hooks = {"request": [_connect_quickly]}
    # The SDK also reads Google's own environment variables. Everything they could change is
    # set here: the key, the address, the API version, and Google's paid platform.
    return genai.Client(
        api_key=api_key,
        enterprise=False,
        vertexai=False,
        http_options=types.HttpOptions(
            base_url="https://generativelanguage.googleapis.com/",
            api_version=api_version,
            timeout=seconds * 1000,
            retry_options=types.HttpRetryOptions(attempts=1),  # the queue retries
            httpx_client=http,
        ),
    )


@contextmanager
def _our_names() -> Iterator[None]:
    """Turns every failure of the SDK into a CallFailed."""
    try:
        yield
    except errors.APIError as exc:
        raise _failure(exc) from None
    except httpx2.TransportError as exc:
        never_sent = isinstance(exc, httpx2.ConnectError | httpx2.ConnectTimeout)
        kind = "timeout" if isinstance(exc, httpx2.TimeoutException) else "connection"
        raise CallFailed(kind, billed=not never_sent) from None
    except ValueError:  # an answer that isn't even the API's own JSON
        raise CallFailed("server_error", billed=True) from None


class GeminiProvider:
    name = "gemini"

    def __init__(self, api_key: str, http_client: httpx2.Client | None = None) -> None:
        self._client = _client(api_key, TIMEOUT_SECONDS, http_client, "v1")

    def generate_structured(self, request: LLMRequest) -> LLMResult:
        # No temperature: this model ignores it.
        with _our_names():
            response = self._client.models.generate_content(
                model=request.model,
                contents=types.Content(
                    role="user", parts=[_part(part) for part in request.content]
                ),
                config=types.GenerateContentConfig(
                    system_instruction=request.system,
                    max_output_tokens=request.max_tokens,
                    thinking_config=types.ThinkingConfig(thinking_level=_LEVELS[request.effort]),
                    response_mime_type="application/json",
                    response_json_schema=without_references(request.schema),
                ),
            )
        return _result(response)


class GeminiEmbeddings:
    name = "gemini"

    def __init__(self, api_key: str, http_client: httpx2.Client | None = None) -> None:
        # Google describes embeddings only for v1beta (29 Dec 2026).
        self._client = _client(api_key, embeddings.TIMEOUT_SECONDS, http_client, "v1beta")

    def embed(self, request: EmbeddingRequest) -> EmbeddingResult:
        # Each text in a Content of its own. Plain texts in a list would come back as one embedding
        # of all of them. No task_type: this model ignores it, so the task is in the text.
        contents: list[Any] = [
            types.Content(role="user", parts=[types.Part(text=text)]) for text in request.texts
        ]
        with _our_names():
            response = self._client.models.embed_content(
                model=request.model,
                contents=contents,
                config=types.EmbedContentConfig(output_dimensionality=request.dimensions),
            )
        used = response.usage_metadata
        return EmbeddingResult(
            vectors=tuple(tuple(each.values or ()) for each in response.embeddings or ()),
            input_tokens=used.prompt_token_count if used else None,
        )


def _connect_quickly(request: httpx2.Request) -> None:
    """The SDK has one time limit for everything. Connecting gets a shorter one."""
    request.extensions["timeout"]["connect"] = 5


def _part(part: Any) -> types.Part:
    if isinstance(part, Text):
        return types.Part(text=part.text)
    return types.Part(inline_data=types.Blob(data=part.data, mime_type=part.media_type))


def _result(response: types.GenerateContentResponse) -> LLMResult:
    used = response.usage_metadata or types.GenerateContentResponseUsageMetadata()
    text, stop_reason = "", "blocked"  # no candidate: the question itself was refused
    if response.candidates:
        [candidate, *_] = response.candidates
        parts = (candidate.content.parts if candidate.content else None) or []
        text = "".join(part.text or "" for part in parts if not part.thought)
        reason = candidate.finish_reason
        stop_reason = "end_turn" if reason == "STOP" else str(reason.value if reason else "unknown")
    return LLMResult(
        text=text,
        stop_reason=stop_reason.lower(),
        input_tokens=used.prompt_token_count or 0,
        # Thinking is reported apart, but costs the same as the answer.
        output_tokens=(used.candidates_token_count or 0) + (used.thoughts_token_count or 0),
        cached_tokens=used.cached_content_token_count,
    )


def _failure(error: errors.APIError) -> CallFailed:
    """Google's details choose our word for it, and go no further: they can quote us."""
    details = json.dumps(error.details, default=str)
    if error.code in (408, 504):
        return CallFailed("timeout", billed=True)
    if error.code in (401, 403, 404) or "API_KEY_INVALID" in details:
        return CallFailed("not_authorised", billed=False)
    if error.code == 429:
        # Seen in practice, not in Google's documentation. Unrecognised, it is "rate_limited".
        return CallFailed("daily_limit" if "PerDay" in details else "rate_limited", billed=False)
    return CallFailed("server_error" if error.code >= 500 else "bad_request", billed=False)
