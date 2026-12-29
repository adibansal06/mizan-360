"""The retrieval suite: does the search find the right section of the policies?

It uses the app's own code and SQL, for a made-up client in one transaction that is never saved.
Every embedding is stored, so CI replays the same search without Google.
"""

import json
import statistics
import sys
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import date
from decimal import Decimal
from functools import partial
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from mizan import policies
from mizan.config import EmbeddingSettings, get_settings
from mizan.db import make_engine, scope_to_org
from mizan.embeddings import (
    KIND,
    Embedding,
    EmbeddingProvider,
    EmbeddingRequest,
    EmbeddingResult,
    RecordingEmbeddings,
    ReplayEmbeddings,
    as_document,
    as_question,
    embed_checked,
    embedder_from,
    text_hash,
)
from mizan.models import ChunkEmbedding, Org, TextChunk
from mizan.prices import embedding_cost
from mizan.search import LIMITS, Found, Limits, Way, ranked

ROOT = Path(__file__).resolve().parents[1]
POLICIES = ROOT / "eval" / "datasets" / "policies"
ANSWERS = ROOT / "eval" / "answers" / "retrieval"
RESULTS = ROOT / "eval" / "results" / "retrieval"
CALLS = ANSWERS / "calls.jsonl"  # every real call: how many texts, tokens and milliseconds
MAX_CALLS = 60  # real ones, over all runs together
INVOICE_DATE = date(2026, 12, 15)  # for a question that names no other


def questions(split: str) -> list[dict[str, Any]]:
    listed = json.loads((POLICIES / "questions.json").read_text("utf-8"))["questions"]
    return [question for question in listed if question["split"] == split]


# ---- Real calls ----


class Counted:
    """Writes down every real call, and stops at the limit."""

    def __init__(self, provider: EmbeddingProvider, max_calls: int) -> None:
        self.name = provider.name
        self._provider, self._max_calls = provider, max_calls

    def embed(self, request: EmbeddingRequest) -> EmbeddingResult:
        if len(calls()) >= self._max_calls:
            sys.exit(f"{self._max_calls} real calls were made already")
        entry: dict[str, Any] = {"texts": len(request.texts), "status": "failed", "tokens": None}
        started = time.monotonic()
        try:
            result = embed_checked(self._provider, request)
            entry |= {"status": "ok", "tokens": result.input_tokens}
            return result
        finally:
            entry["ms"] = round((time.monotonic() - started) * 1000)
            CALLS.parent.mkdir(parents=True, exist_ok=True)
            with CALLS.open("a", encoding="utf-8", newline="\n") as file:
                file.write(json.dumps(entry) + "\n")


def calls() -> list[dict[str, Any]]:
    if not CALLS.is_file():
        return []
    return [json.loads(line) for line in CALLS.read_text("utf-8").splitlines()]


# ---- The made-up client ----


@dataclass(frozen=True)
class Client:
    db: Session
    org_id: UUID
    vendor_id: UUID | None  # V04, the one with an agreement


def prepare(db: Session, provider: EmbeddingProvider) -> Client:
    """In the caller's transaction, which must be rolled back."""
    org = Org(name=f"Retrieval eval {uuid4()}")
    db.add(org)
    db.flush()
    scope_to_org(db, org.id)
    for file in policies.read_folder(POLICIES):
        policies.add(db, org.id, file)
    chunks = db.scalars(
        select(TextChunk).order_by(TextChunk.title, TextChunk.document_version, TextChunk.position)
    ).all()
    for document_id in dict.fromkeys(chunk.document_id for chunk in chunks):
        own = [chunk for chunk in chunks if chunk.document_id == document_id]
        texts = [as_document(chunk.title, chunk.heading, chunk.text) for chunk in own]
        vectors = provider.embed(EmbeddingRequest(texts)).vectors  # one call, as in the app
        for chunk, sent, vector in zip(own, texts, vectors, strict=True):
            db.execute(
                insert(ChunkEmbedding).values(
                    chunk_id=chunk.id, **KIND._asdict(), text_hash=text_hash(sent), embedding=vector
                )
            )
    [vendor_id] = {chunk.vendor_id for chunk in chunks if chunk.vendor_id}
    return Client(db, org.id, vendor_id)


Asked = tuple[dict[str, Any], Embedding]


def embedded(asked: list[dict[str, Any]], provider: EmbeddingProvider) -> list[Asked]:
    """One call for each question, as in the app."""
    return [
        (question, provider.embed(EmbeddingRequest([as_question(question["question"])])).vectors[0])
        for question in asked
    ]


# ---- The score ----


def find(client: Client, asked: Asked, way: Way, limits: Limits = LIMITS) -> list[Found]:
    question, vector = asked
    vendor = question["vendor"]
    return ranked(
        client.db,
        client.org_id,
        question["question"],
        None if way is Way.WORDS else vector,
        # Any vendor but V04 has no document, so any other id is the same.
        vendor_id=client.vendor_id if vendor == "V04" else uuid4() if vendor else None,
        on=date.fromisoformat(question.get("invoice_date", INVOICE_DATE.isoformat())),
        use_words=way is not Way.MEANING,
        limits=limits,
    )


def place_of_the_right_one(client: Client, question: dict[str, Any], found: list[Found]) -> int:
    """From 1. 0: it isn't there."""
    titles = {file.file_name: file for file in policies.read_folder(POLICIES)}
    if question["document"] is None:
        return 0
    file = titles[question["document"]]
    right = (file.title, file.version, question["page"], question["section"])
    places = [(s.title, s.version, s.page_no, s.heading) for s in found]
    return places.index(right) + 1 if right in places else 0


def score(client: Client, asked: list[Asked], way: Way, limits: Limits = LIMITS) -> dict[str, Any]:
    places: dict[str, int] = {}
    empty: dict[str, bool] = {}
    for each in asked:
        found = find(client, each, way, limits)
        places[each[0]["id"]] = place_of_the_right_one(client, each[0], found)
        empty[each[0]["id"]] = not found
    with_answer = [q["id"] for q, _ in asked if q["document"]]
    without = [q["id"] for q, _ in asked if not q["document"]]
    ranks = [places[name] for name in with_answer]
    return {
        "questions_with_an_answer": len(with_answer),
        "right_one_first": sum(rank == 1 for rank in ranks),
        "right_one_in_first_three": sum(1 <= rank <= 3 for rank in ranks),
        "mrr": round(sum(1 / rank for rank in ranks if rank) / len(ranks), 3),
        "questions_without_an_answer": len(without),
        "rightly_nothing_suitable": sum(empty[name] for name in without),
        "wrongly_nothing_suitable": sum(empty[name] for name in with_answer),
        "place_of_the_right_one": {name: places[name] for name in with_answer},
        "wrongly_found_something": [name for name in without if not empty[name]],
    }


def _milliseconds(work: Callable[[], object]) -> float:
    started = time.perf_counter()
    work()
    return (time.perf_counter() - started) * 1000


def report(client: Client, split: str, asked: list[Asked]) -> dict[str, Any]:
    searches = [
        _milliseconds(partial(find, client, each, Way.BOTH)) for each in asked for _ in range(5)
    ]
    single = [call["ms"] for call in calls() if call["texts"] == 1 and call["status"] == "ok"]
    return {
        "note": f"Only {len(asked)} questions about 5 synthetic documents. A small set: one"
        " question more or less changes every number.",
        "split": split,
        "kind": KIND._asdict(),
        "limits": asdict(LIMITS),
        "ways": {way.value: score(client, asked, way) for way in Way},
        "time_ms": {
            "search_in_postgres_median": round(statistics.median(searches), 1),
            "search_in_postgres_slowest": round(max(searches), 1),
            "embedding_a_question_at_google_median": round(statistics.median(single)),
            "embedding_a_question_at_google_slowest": max(single),
        },
    }


def without_times(found: dict[str, Any]) -> dict[str, Any]:
    return {name: value for name, value in found.items() if name != "time_ms"}


def as_text(found: dict[str, Any]) -> str:
    lines = [f"{found['split']}: {found['note']}", ""]
    lines.append(f"{'':8} {'first':>8} {'in 3':>8} {'MRR':>6} {'rightly nothing':>16}")
    for way, s in found["ways"].items():
        total, none = s["questions_with_an_answer"], s["questions_without_an_answer"]
        lines.append(
            f"{way:8} {s['right_one_first']:>5}/{total} {s['right_one_in_first_three']:>5}/{total}"
            f" {s['mrr']:>6} {s['rightly_nothing_suitable']:>14}/{none}"
        )
    return "\n".join([*lines, "", json.dumps(found["time_ms"])])


def command(split: str, replay: bool, max_calls: int) -> int:
    if split not in ("dev", "eval"):
        sys.exit("The retrieval suite has two splits: dev and eval")
    result_file = RESULTS / f"{split}.json"
    if split == "eval" and not replay and result_file.exists():
        sys.exit("The eval questions are asked once. Use --replay to see the result again")
    provider: EmbeddingProvider = ReplayEmbeddings(ANSWERS)
    if not replay:
        real = embedder_from(EmbeddingSettings()).provider
        if real is None:
            sys.exit("No GEMINI_API_KEY. Use --replay for the stored answers")
        provider = RecordingEmbeddings(Counted(real, max_calls), ANSWERS)
    engine = make_engine(get_settings())
    try:
        with Session(engine) as db:  # never committed
            client = prepare(db, provider)
            found = report(client, split, embedded(questions(split), provider))
    finally:
        engine.dispose()
    print(as_text(found))
    made = [call for call in calls() if call["status"] == "ok"]
    price = embedding_cost(KIND.model, sum(call["tokens"] or 0 for call in made))
    print(f"Real calls so far: {len(calls())}, ${price.quantize(Decimal('0.000001'))} if paid for")
    if not replay:
        RESULTS.mkdir(parents=True, exist_ok=True)
        text = json.dumps(found, indent=1, ensure_ascii=False) + "\n"
        result_file.write_text(text, "utf-8", newline="\n")
        print(f"Saved {result_file.relative_to(ROOT)}")
    return 0
