"""The embedding adapter. The real SDK, with the network replaced: Google is never called here."""

import json
import math
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx2
import pytest

from mizan import embeddings
from mizan.config import EmbeddingSettings
from mizan.embeddings import (
    KIND,
    EmbeddingRequest,
    RecordingEmbeddings,
    ReplayEmbeddings,
    as_document,
    as_question,
    embed_checked,
    embedder_from,
    worst_cost,
)
from mizan.external import CallFailed
from mizan.gemini import GeminiEmbeddings
from mizan.llm import NotRecorded
from mizan.logging import configure_logging
from tests.embeddings import FakeEmbeddings, pointing, result


def google(answer: Any) -> tuple[GeminiEmbeddings, list[httpx2.Request]]:
    seen: list[httpx2.Request] = []

    def respond(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        if isinstance(answer, Exception):
            raise answer
        return answer  # type: ignore[no-any-return]

    client = httpx2.Client(transport=httpx2.MockTransport(respond))
    return GeminiEmbeddings("test-key", http_client=client), seen


def reply(count: int) -> httpx2.Response:
    vectors = [{"values": pointing(n)} for n in range(count)]
    body = {"embeddings": vectors, "usageMetadata": {"promptTokenCount": 12}}
    return httpx2.Response(200, json=body)


REQUEST = EmbeddingRequest(["one", "two", "three"])


def test_each_text_has_a_content_of_its_own_and_gets_its_own_embedding() -> None:
    model, seen = google(reply(3))
    answer = embed_checked(model, REQUEST)
    assert [vector.index(1.0) for vector in answer.vectors] == [0, 1, 2]  # in the same order
    assert answer.input_tokens == 12
    [request] = seen
    assert request.url.host == "generativelanguage.googleapis.com"
    assert "test-key" not in str(request.url)
    sent = json.loads(request.content)["requests"]
    assert [each["content"]["parts"] for each in sent] == [
        [{"text": "one"}], [{"text": "two"}], [{"text": "three"}],
    ]  # fmt: skip
    assert {each["model"] for each in sent} == {f"models/{KIND.model}"}
    assert "taskType" not in request.content.decode()  # this model ignores it
    assert request.content.decode().count("1024") == 3


@pytest.mark.parametrize("count", [0, 1, 2, 4])
def test_any_other_number_of_embeddings_is_refused(count: int) -> None:
    with pytest.raises(CallFailed, match="bad_answer"):
        embed_checked(google(reply(count))[0], REQUEST)


@pytest.mark.parametrize(
    "vector", [pointing(0, dimensions=768), (), (0.0,) * 1024, (math.nan,) * 1024]
)
def test_an_embedding_that_cannot_be_compared_is_refused(vector: tuple[float, ...]) -> None:
    fake = FakeEmbeddings(result([vector]))
    with pytest.raises(CallFailed, match="bad_answer"):
        embed_checked(fake, EmbeddingRequest(["one"]))


@pytest.mark.parametrize(
    ("answer", "kind"),
    [
        (httpx2.Response(429, json={"error": {"code": 429, "message": "secret"}}), "rate_limited"),
        (httpx2.Response(503, json={"error": {"code": 503, "message": "secret"}}), "server_error"),
        (httpx2.ReadTimeout("secret"), "timeout"),
        (httpx2.ConnectError("secret"), "connection"),
    ],
)
def test_failures_have_our_names_and_no_text_is_logged(
    answer: Any, kind: str, capsys: pytest.CaptureFixture[str]
) -> None:
    configure_logging("DEBUG")
    model, seen = google(answer)
    with pytest.raises(CallFailed) as error:
        model.embed(EmbeddingRequest(["a private question"]))
    assert error.value.kind == kind and len(seen) == 1
    assert seen[0].extensions["timeout"]["read"] == embeddings.TIMEOUT_SECONDS
    output = capsys.readouterr()
    for secret in ("secret", "private question", "test-key"):
        assert secret not in output.out + output.err + str(error.value)


def test_the_task_stands_in_the_text() -> None:
    assert as_question("Who pays?") == "task: search result | query: Who pays?"
    assert as_document("Terms", "2. Due date", "x") == "title: Terms: 2. Due date | text: x"


def test_without_a_key_there_is_no_provider() -> None:
    def made(**values: Any) -> Any:
        return embedder_from(EmbeddingSettings(_env_file=None, **values)).provider

    assert made(gemini_api_key=None) is None
    assert isinstance(made(gemini_api_key="g"), GeminiEmbeddings)


def test_the_worst_case_is_more_than_the_price_of_the_text() -> None:
    assert worst_cost(EmbeddingRequest(["x" * 2_000_000])) >= Decimal("0.20")


def test_stored_answers_are_replayed_exactly_and_never_asked_for_again(tmp_path: Path) -> None:
    third = tuple(n / 3 for n in range(1, 1025))
    fake = FakeEmbeddings(result([pointing(0), third]))
    recording = RecordingEmbeddings(fake, tmp_path)
    first = recording.embed(EmbeddingRequest(["one", "two"]))
    again = recording.embed(EmbeddingRequest(["two", "one", "new"]))
    assert fake.texts == ["one", "two", "new"]
    assert again.vectors[:2] == first.vectors[::-1]
    replayed = ReplayEmbeddings(tmp_path).embed(EmbeddingRequest(["two"]))
    assert replayed.vectors == (first.vectors[1],)
    assert replayed.vectors[0] == pytest.approx(third, rel=1e-6)
    with pytest.raises(NotRecorded):
        ReplayEmbeddings(tmp_path).embed(EmbeddingRequest(["other"]))
