"""A stand-in for the embedding provider, for tests: texts about the same topic get embeddings that
point the same way."""

import zlib
from collections.abc import Sequence
from typing import Any

from mizan.embeddings import Embedder, Embedding, EmbeddingRequest, EmbeddingResult

# Each topic is one direction. The words of a topic mean the same here.
TOPICS: tuple[tuple[str, ...], ...] = (
    ("price", "costs"),
    ("delivery", "shipment"),
    ("freight", "haulage"),
    ("duplicate", "twice"),
    ("email", "write"),
)


def pointing(*topics: int, dimensions: int = 1024) -> Embedding:
    return tuple(1.0 if n in topics else 0.001 for n in range(dimensions))


def about(text: str) -> Embedding:
    lower = text.lower()
    found = [n for n, words in enumerate(TOPICS) if any(word in lower for word in words)]
    # A text about none of them means something of its own.
    return pointing(*(found or [len(TOPICS) + zlib.crc32(text.encode()) % 1000]))


class FakeEmbeddings:
    """`steps`: these answers or failures come first."""

    name = "gemini"

    def __init__(self, *steps: EmbeddingResult | Exception) -> None:
        self.steps = list(steps)
        self.requests: list[EmbeddingRequest] = []

    @property
    def texts(self) -> list[str]:
        return [text for request in self.requests for text in request.texts]

    def embed(self, request: EmbeddingRequest) -> EmbeddingResult:
        self.requests.append(request)
        if self.steps:
            step = self.steps.pop(0)
            if isinstance(step, Exception):
                raise step
            return step
        return EmbeddingResult(tuple(map(about, request.texts)), 10 * len(request.texts))


def make_embedder(*steps: Any, **changes: Any) -> tuple[Embedder, FakeEmbeddings]:
    provider = FakeEmbeddings(*steps)
    return Embedder(**{"provider": provider, **changes}), provider


def result(vectors: Sequence[Embedding]) -> EmbeddingResult:
    return EmbeddingResult(tuple(vectors), 10)
