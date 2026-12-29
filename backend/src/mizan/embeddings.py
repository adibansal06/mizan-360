"""Embeddings: a text as numbers, so that texts that mean the same are close together
(docs/ARCHITECTURE.md F7 and F12, ADR-006b). Gemini is in mizan.gemini.

Two embeddings may be compared only if their model, size and text format are the same. `KIND` is
the one in use.
"""

import base64
import hashlib
import json
import math
import struct
from collections import OrderedDict
from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from threading import Lock
from typing import NamedTuple, Protocol
from uuid import UUID

from mizan.config import EmbeddingSettings
from mizan.external import CallFailed
from mizan.llm import NotRecorded
from mizan.prices import embedding_cost

TIMEOUT_SECONDS = 20
MAX_TOKENS = 8192  # for one text. Google silently ignores what is longer


class Kind(NamedTuple):
    model: str
    dimensions: int
    text_format: str  # the version of as_question() and as_document()


KIND = Kind("gemini-embedding-2", 1024, "search-1")


def as_question(text: str) -> str:
    """This model ignores Google's task_type. The task stands in the text."""
    return f"task: search result | query: {text}"


def as_document(title: str, heading: str, text: str) -> str:
    return f"title: {title}: {heading} | text: {text}"


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


Embedding = tuple[float, ...]


@dataclass(frozen=True)
class EmbeddingRequest:
    texts: Sequence[str]  # already in our format
    model: str = KIND.model
    dimensions: int = KIND.dimensions


@dataclass(frozen=True)
class EmbeddingResult:
    vectors: tuple[Embedding, ...]  # one for each text, in the same order
    input_tokens: int | None  # None: the service didn't say


class EmbeddingProvider(Protocol):
    @property
    def name(self) -> str: ...

    def embed(self, request: EmbeddingRequest) -> EmbeddingResult:
        """One attempt. Raises CallFailed."""


def embed_checked(provider: EmbeddingProvider, request: EmbeddingRequest) -> EmbeddingResult:
    """Refuses anything but one usable embedding for each text. Several texts can come back as one
    embedding of all of them, which would look right and find the wrong sections."""
    result = provider.embed(request)
    right = len(result.vectors) == len(request.texts) and all(
        len(vector) == request.dimensions and all(map(math.isfinite, vector)) and any(vector)
        for vector in result.vectors
    )
    if not right:
        raise CallFailed("bad_answer", billed=True)
    return result


def most_tokens(text: str) -> int:
    """More than the text can have: two bytes for each token."""
    return len(text.encode()) // 2 + 1


def worst_cost(request: EmbeddingRequest) -> Decimal:
    return embedding_cost(request.model, sum(map(most_tokens, request.texts)))


class Asked:
    """The last questions of this process, so that the same one isn't sent twice in a row. Kept as
    a hash, and apart for each client."""

    def __init__(self, size: int = 500) -> None:
        self._size = size
        self._known: OrderedDict[tuple[UUID, str], Embedding] = OrderedDict()
        self._lock = Lock()  # the api answers several requests at once

    def get(self, org_id: UUID, question: str) -> Embedding | None:
        with self._lock:
            return self._known.get((org_id, text_hash(question)))

    def keep(self, org_id: UUID, question: str, embedding: Embedding) -> None:
        with self._lock:
            self._known[org_id, text_hash(question)] = embedding
            if len(self._known) > self._size:
                self._known.popitem(last=False)


@dataclass(frozen=True)
class Embedder:
    """What the api and the worker need to use embeddings."""

    provider: EmbeddingProvider | None = None  # None: no API key
    daily_budget: Decimal = Decimal("2.00")  # shared with the reading AI
    document_budget: Decimal = Decimal("0.10")
    fault: str | None = None
    asked: Asked = field(default_factory=Asked, repr=False, compare=False)


def embedder_from(settings: EmbeddingSettings, fault: str | None = None) -> Embedder:
    provider: EmbeddingProvider | None = None
    if settings.gemini_api_key is not None:
        from mizan.gemini import GeminiEmbeddings  # slow to import, so only when it is used

        provider = GeminiEmbeddings(settings.gemini_api_key.get_secret_value())
    return Embedder(
        provider, settings.llm_daily_budget_usd, settings.llm_per_document_budget_usd, fault
    )


# ---- Record and replay, for the evals and CI. One file for each text. ----


def _file(folder: Path, request: EmbeddingRequest, text: str) -> Path:
    key = json.dumps([request.model, request.dimensions, text])
    return folder / f"{text_hash(key)}.json"


class ReplayEmbeddings:
    name = "replay"

    def __init__(self, folder: Path) -> None:
        self._folder = folder

    def embed(self, request: EmbeddingRequest) -> EmbeddingResult:
        vectors = []
        for text in request.texts:
            path = _file(self._folder, request, text)
            if not path.is_file():
                raise NotRecorded(path.name)
            packed = base64.b64decode(json.loads(path.read_text("utf-8"))["float32"])
            vectors.append(struct.unpack(f"<{len(packed) // 4}f", packed))
        return EmbeddingResult(tuple(vectors), input_tokens=None)


class RecordingEmbeddings:
    """Asks the real provider and stores the answer. A stored text isn't sent again."""

    def __init__(self, provider: EmbeddingProvider, folder: Path) -> None:
        self.name = provider.name
        self._provider, self._folder = provider, folder

    def embed(self, request: EmbeddingRequest) -> EmbeddingResult:
        new = [t for t in request.texts if not _file(self._folder, request, t).is_file()]
        tokens: int | None = 0
        if new:
            asked = EmbeddingRequest(new, request.model, request.dimensions)
            result = embed_checked(self._provider, asked)
            tokens = result.input_tokens
            self._folder.mkdir(parents=True, exist_ok=True)
            for text, vector in zip(new, result.vectors, strict=True):
                # Postgres keeps 32 bits of each number too, so nothing is lost.
                packed = base64.b64encode(struct.pack(f"<{len(vector)}f", *vector)).decode()
                stored = json.dumps({"model": request.model, "text": text, "float32": packed})
                _file(self._folder, request, text).write_text(stored + "\n", "utf-8", newline="\n")
        stored_ones = ReplayEmbeddings(self._folder).embed(request)
        return EmbeddingResult(stored_ones.vectors, tokens)
