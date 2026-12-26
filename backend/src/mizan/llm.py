"""The AI provider (docs/ARCHITECTURE.md F12). One real implementation; ReplayProvider plays back
stored answers, so tests and CI need no key and no network."""

import base64
import hashlib
import json
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal, Protocol

import anthropic
import httpx2

from mizan.external import CallFailed
from mizan.prices import cost

TIMEOUT_SECONDS = 60  # for the answer, after at most 5 to connect
MAX_IMAGE_TOKENS = 4784  # the provider makes larger pictures smaller

Effort = Literal["low", "medium", "high"]


@dataclass(frozen=True)
class Text:
    text: str


@dataclass(frozen=True)
class Image:
    png: bytes


@dataclass(frozen=True)
class LLMRequest:
    model: str
    effort: Effort
    system: str
    content: Sequence[Text | Image]
    schema: dict[str, Any]
    max_tokens: int  # includes the model's thinking


@dataclass(frozen=True)
class LLMResult:
    text: str
    stop_reason: str  # only "end_turn" means a complete answer
    input_tokens: int
    output_tokens: int


class LLMProvider(Protocol):
    @property
    def name(self) -> str: ...

    def generate_structured(self, request: LLMRequest) -> LLMResult:
        """One attempt. Raises CallFailed."""


def _image_tokens(png: bytes) -> int:
    width, height = int.from_bytes(png[16:20]), int.from_bytes(png[20:24])
    return min(-(-width // 28) * -(-height // 28), MAX_IMAGE_TOKENS)


def worst_cost(request: LLMRequest) -> Decimal:
    """More than the call can cost: two bytes per token, and the whole output used."""
    written = [request.system, json.dumps(request.schema)]
    written += [part.text for part in request.content if isinstance(part, Text)]
    tokens = 500 + sum(len(text.encode()) // 2 + 1 for text in written)
    tokens += sum(_image_tokens(part.png) for part in request.content if isinstance(part, Image))
    return cost(request.model, tokens, request.max_tokens)


class AnthropicProvider:
    name = "anthropic"

    def __init__(self, api_key: str, http_client: httpx2.Client | None = None) -> None:
        self._client = anthropic.Anthropic(
            api_key=api_key,
            max_retries=0,  # the queue retries, so that every attempt is seen and counted
            timeout=anthropic.Timeout(TIMEOUT_SECONDS, connect=5),
            http_client=http_client,
        )

    def generate_structured(self, request: LLMRequest) -> LLMResult:
        # No temperature: these models refuse one. Thinking can't be switched off on both, so
        # effort is what limits it.
        try:
            message = self._client.messages.create(
                model=request.model,
                max_tokens=request.max_tokens,
                system=request.system,
                messages=[{"role": "user", "content": [_part(part) for part in request.content]}],
                output_config={
                    "effort": request.effort,
                    "format": {"type": "json_schema", "schema": request.schema},
                },
            )
        except anthropic.APIStatusError as exc:
            raise _status_failure(exc.status_code) from None
        except anthropic.APIConnectionError as exc:  # includes timeouts
            never_sent = isinstance(exc.__cause__, httpx2.ConnectError | httpx2.ConnectTimeout)
            kind = "timeout" if isinstance(exc, anthropic.APITimeoutError) else "connection"
            raise CallFailed(kind, billed=not never_sent) from None
        usage = message.usage
        cached = (usage.cache_creation_input_tokens or 0) + (usage.cache_read_input_tokens or 0)
        texts = [block.text for block in message.content if block.type == "text"]
        return LLMResult(
            text=texts[-1] if texts else "",
            stop_reason=message.stop_reason or "unknown",
            input_tokens=usage.input_tokens + cached,
            output_tokens=usage.output_tokens,
        )


def _part(part: Text | Image) -> anthropic.types.TextBlockParam | anthropic.types.ImageBlockParam:
    if isinstance(part, Text):
        return {"type": "text", "text": part.text}
    data = base64.b64encode(part.png).decode()
    return {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": data}}


def _status_failure(status: int) -> CallFailed:
    if status in (408, 504):
        return CallFailed("timeout", billed=True)
    if status in (401, 403, 404):  # 404: this key can't use the model, or it doesn't exist
        return CallFailed("not_authorised", billed=False)
    if status == 429:
        return CallFailed("rate_limited", billed=False)
    return CallFailed("server_error" if status >= 500 else "bad_request", billed=False)


# ---- Record and replay ----


def request_key(request: LLMRequest) -> str:
    """The same for the same question to the same model."""
    parts = [
        part.text if isinstance(part, Text) else hashlib.sha256(part.png).hexdigest()
        for part in request.content
    ]
    question = [request.model, request.effort, request.max_tokens, request.system, request.schema]
    return hashlib.sha256(json.dumps([*question, parts]).encode()).hexdigest()


class NotRecorded(Exception):
    """No stored answer for this request."""


class ReplayProvider:
    name = "replay"

    def __init__(self, folder: Path) -> None:
        self._folder = folder

    def generate_structured(self, request: LLMRequest) -> LLMResult:
        path = self._folder / f"{request_key(request)}.json"
        if not path.is_file():
            raise NotRecorded(path.name)
        return LLMResult(**json.loads(path.read_text("utf-8")))


class RecordingProvider:
    """Asks the real provider and stores the answer, for ReplayProvider."""

    def __init__(self, provider: LLMProvider, folder: Path) -> None:
        self.name = provider.name
        self._provider, self._folder = provider, folder

    def generate_structured(self, request: LLMRequest) -> LLMResult:
        result = self._provider.generate_structured(request)
        self._folder.mkdir(parents=True, exist_ok=True)
        path = self._folder / f"{request_key(request)}.json"
        path.write_text(
            json.dumps(asdict(result), ensure_ascii=False, indent=1) + "\n", "utf-8", newline="\n"
        )
        return result
