"""Finds the sections of the customer's policies that answer a question (ARCHITECTURE F7).

By words (Postgres full-text search) and by meaning (embeddings), joined by their ranks. Which
sections may be found at all is decided in the SQL, before anything is ranked.
"""

from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from uuid import UUID

import structlog
from sqlalchemy import Engine, bindparam, text
from sqlalchemy.orm import Session
from sqlalchemy.types import Date, Text, Uuid

from mizan import embedding_calls
from mizan.chunks import CHUNKER_VERSION
from mizan.db import scope_to_org
from mizan.embedding_calls import NotConfigured
from mizan.embeddings import KIND, Embedder, Embedding, as_question
from mizan.external import CallFailed
from mizan.jobs import TransientError
from mizan.llm_calls import BudgetExceeded
from mizan.models import vector_text

log = structlog.get_logger(__name__)

MAX_RESULTS = 5
MAX_QUESTION = 1000  # characters. The rest is ignored here, and refused by the API


class Way(StrEnum):
    WORDS = "words"
    MEANING = "meaning"
    BOTH = "both"


@dataclass(frozen=True)
class Limits:
    """What isn't good enough to be shown. Chosen with the dev questions only (ADR-006b)."""

    max_distance: float = 0.30  # cosine distance: 0 is the same meaning
    # The share of the question's own words that a section must contain to be found by words. Words
    # prove less than meaning, so beside a search by meaning they must fit better.
    min_share_alone: float = 0.5
    min_share_beside_meaning: float = 0.7


LIMITS = Limits()


@dataclass(frozen=True)
class Found:
    chunk_id: UUID
    document_id: UUID
    title: str
    version: int
    valid_from: date
    valid_to: date | None
    vendor_id: UUID | None
    page_no: int
    heading: str
    text: str
    found_by: Way


@dataclass(frozen=True)
class Answer:
    sections: list[Found]  # the best first. Empty: nothing suitable
    keyword_only: bool  # the search by meaning didn't work this time


# Row-level security hides other clients too. The filter is here as well, so that one mistake in
# either place isn't enough to show another client's policy.
_ALLOWED = """
    SELECT c.* FROM text_chunks c
    WHERE c.org_id = :org_id
      AND c.chunker_version = :chunker
      AND c.valid_from <= :on AND (c.valid_to IS NULL OR c.valid_to >= :on)
      AND (c.vendor_id IS NULL OR c.vendor_id = :vendor_id)
"""

_EMBEDDED = """
    SELECT e.chunk_id, e.embedding FROM chunk_embeddings e
    WHERE e.org_id = :org_id AND e.model = :model AND e.dimensions = :dimensions
      AND e.text_format = :text_format
"""

# With no allowed section there is nothing to ask Google for either.
_IS_READY = f"""
    SELECT coalesce(bool_and(e.chunk_id IS NOT NULL), false) AS ready, count(*) > 0 AS any
    FROM ({_ALLOWED}) c LEFT JOIN ({_EMBEDDED}) e ON e.chunk_id = c.id
"""  # noqa: S608 - fixed text, and every value is bound

# A question's words are joined by "or": hardly any section has all of them. Reciprocal Rank Fusion
# adds 1 / (60 + rank) for each way that found a section, so the two kinds of score, which can't be
# compared, never have to be.
_SEARCH = f"""
    WITH allowed AS ({_ALLOWED}),
    asked AS MATERIALIZED (  -- once, not again for every section
        SELECT replace(plainto_tsquery('english', :question)::text, '&', '|')::tsquery AS query,
               tsvector_to_array(to_tsvector('english', :question)) AS words,
               CAST(:vector AS vector) AS vector
    ),
    by_words AS (
        SELECT id, row_number() OVER (ORDER BY share DESC, rank DESC, title, position, id) AS place
        FROM (
            SELECT c.id, c.title, c.position, ts_rank_cd(c.words, asked.query) AS rank,
                   cardinality(ARRAY(SELECT unnest(tsvector_to_array(c.words))
                                     INTERSECT SELECT unnest(asked.words)))::float
                   / cardinality(asked.words) AS share
            FROM allowed c, asked
            WHERE :use_words AND c.words @@ asked.query
        ) matching
        WHERE share >= :min_share
        ORDER BY place LIMIT 20
    ),
    by_meaning AS (
        SELECT id, row_number() OVER (ORDER BY distance, title, position, id) AS place
        FROM (
            SELECT c.id, c.title, c.position, e.embedding <=> asked.vector AS distance
            FROM allowed c JOIN ({_EMBEDDED}) e ON e.chunk_id = c.id, asked
            WHERE asked.vector IS NOT NULL
        ) near
        WHERE distance <= :max_distance
        ORDER BY place LIMIT 20
    )
    SELECT c.id AS chunk_id, c.document_id, c.title, c.document_version AS version, c.valid_from,
           c.valid_to, c.vendor_id, c.page_no, c.heading, c.text,
           CASE WHEN w.id IS NULL THEN 'meaning' WHEN m.id IS NULL THEN 'words' ELSE 'both' END
               AS found_by
    FROM by_words w FULL JOIN by_meaning m ON m.id = w.id
    JOIN allowed c ON c.id = coalesce(w.id, m.id)
    ORDER BY coalesce(1.0 / (60 + w.place), 0) + coalesce(1.0 / (60 + m.place), 0) DESC,
             m.place NULLS LAST, c.id
    LIMIT :max_results
"""  # noqa: S608 - fixed text, and every value is bound

_TYPES = (
    bindparam("org_id", type_=Uuid()),
    bindparam("vendor_id", type_=Uuid()),
    bindparam("on", type_=Date()),
)
_READY_SQL = text(_IS_READY).bindparams(*_TYPES)
_SEARCH_SQL = text(_SEARCH).bindparams(
    *_TYPES, bindparam("question", type_=Text()), bindparam("vector", type_=Text())
)


def clean(question: str) -> str:
    """Postgres can't take NUL, and nothing can take half of a character pair."""
    whole = question.replace("\0", " ").encode("utf-8", "replace").decode()
    return " ".join(whole.split())[:MAX_QUESTION]


def search(
    engine: Engine,
    org_id: UUID,
    embedder: Embedder,
    question: str,
    *,
    vendor_id: UUID | None,
    on: date,
) -> Answer:
    """`on` is the day on which Mizan checked the invoice, in Indian time. The version that was
    valid then is searched. Never the date printed on the invoice: a supplier could write an old
    date to get older, softer rules. Without a vendor, no vendor's own document is searched."""
    question = clean(question)
    where = {"org_id": org_id, "vendor_id": vendor_id, "on": on}
    if not question:
        return Answer([], keyword_only=False)
    with Session(engine) as db:
        scope_to_org(db, org_id)
        ready, has_sections = db.execute(
            _READY_SQL, {**where, **KIND._asdict(), "chunker": CHUNKER_VERSION}
        ).one()
    if not has_sections:
        return Answer([], keyword_only=False)
    # If even one section has no embedding yet, a search by meaning would pass over it in silence.
    vector = _embedded(engine, org_id, embedder, question) if ready else None
    with Session(engine) as db:
        scope_to_org(db, org_id)
        found = ranked(db, org_id, question, vector, vendor_id=vendor_id, on=on)
    way = "both" if vector else "words"
    log.info("policy_search", way=way, sections=len(found), question_length=len(question))
    return Answer(found, keyword_only=vector is None)


def _embedded(engine: Engine, org_id: UUID, embedder: Embedder, question: str) -> Embedding | None:
    """None: whatever the reason, the search by words must still answer (G12)."""
    known = embedder.asked.get(org_id, question)
    if known is not None:
        return known
    try:
        [vector] = embedding_calls.embed(
            engine, org_id, embedder, [as_question(question)], "question"
        )
    except (NotConfigured, BudgetExceeded, CallFailed, TransientError) as exc:
        log.warning("keyword_search_only", because=type(exc).__name__)
        return None
    embedder.asked.keep(org_id, question, vector)
    return vector


def ranked(
    db: Session,
    org_id: UUID,
    question: str,
    vector: Embedding | None,
    *,
    vendor_id: UUID | None,
    on: date,
    use_words: bool = True,
    limits: Limits = LIMITS,
) -> list[Found]:
    """Without a vector, by words only. Only the evals switch the words off."""
    rows = db.execute(
        _SEARCH_SQL,
        {
            "org_id": org_id,
            "vendor_id": vendor_id,
            "on": on,
            "chunker": CHUNKER_VERSION,
            "question": question,
            "use_words": use_words,
            "vector": vector_text(vector) if vector else None,
            "min_share": limits.min_share_beside_meaning if vector else limits.min_share_alone,
            "max_distance": limits.max_distance,
            "max_results": MAX_RESULTS,
            **KIND._asdict(),
        },
    )
    return [Found(**{**row._mapping, "found_by": Way(row.found_by)}) for row in rows]
