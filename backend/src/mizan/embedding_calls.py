"""Every real call for embeddings goes through `embed`: budget, record, time limit, cost."""

from collections.abc import Sequence
from decimal import Decimal
from typing import Literal
from uuid import UUID

import structlog
from sqlalchemy import Engine, insert, update
from sqlalchemy.orm import Session

from mizan.db import scope_to_org
from mizan.embeddings import (
    KIND,
    Embedder,
    Embedding,
    EmbeddingRequest,
    EmbeddingResult,
    embed_checked,
    worst_cost,
)
from mizan.external import Outcome, call_external
from mizan.llm_calls import check_budget
from mizan.models import EmbeddingCall
from mizan.prices import EMBEDDING_PRICES_VERSION, embedding_cost


class NotConfigured(Exception):
    """There is no API key."""


def embed(
    engine: Engine,
    org_id: UUID,
    embedder: Embedder,
    texts: Sequence[str],
    purpose: Literal["document", "question"],
    document_id: UUID | None = None,
) -> tuple[Embedding, ...]:
    """One attempt. The texts are in our format already (mizan.embeddings). Raises NotConfigured,
    BudgetExceeded, CallFailed, or TransientError if a later attempt may work."""
    provider = embedder.provider
    if provider is None:
        raise NotConfigured
    request = EmbeddingRequest(texts)

    def session() -> Session:
        db = Session(engine)
        scope_to_org(db, org_id)
        return db

    # Each step in a transaction of its own. The worst case counts at once, and stays if the
    # process dies or no answer comes.
    worst = worst_cost(request)
    with session() as db, db.begin():
        check_budget(
            db, org_id, worst, embedder.daily_budget, embedder.document_budget, document_id
        )
        call = db.execute(
            insert(EmbeddingCall)
            .values(
                document_id=document_id,
                purpose=purpose,
                provider=provider.name,
                model=KIND.model,
                text_format=KIND.text_format,
                texts=len(texts),
                status="started",
                cost_usd=worst,
                is_worst_case=True,
                price_version=EMBEDDING_PRICES_VERSION,
                request_id=structlog.contextvars.get_contextvars().get("request_id"),
            )
            .returning(EmbeddingCall.id)
        ).scalar_one()

    def finish(outcome: Outcome[EmbeddingResult]) -> None:
        values: dict[str, object] = {"status": outcome.status, "latency_ms": outcome.latency_ms}
        tokens = outcome.result.input_tokens if outcome.result else None
        if tokens is not None:
            values |= {
                "input_tokens": tokens,
                "cost_usd": embedding_cost(KIND.model, tokens),
                "is_worst_case": False,
            }
        elif not outcome.billed:
            values |= {"cost_usd": Decimal(0), "is_worst_case": False}
        with session() as db, db.begin():
            db.execute(update(EmbeddingCall).where(EmbeddingCall.id == call).values(**values))

    return call_external(
        "embedding", purpose, lambda: embed_checked(provider, request),
        finish=finish, unavailable="ai_unavailable", fault=embedder.fault,
    ).vectors  # fmt: skip
