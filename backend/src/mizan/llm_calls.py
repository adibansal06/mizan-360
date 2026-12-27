"""What the AI may cost, and what it did cost (PRODUCT_REQUIREMENTS §3b, G4).

The daily budget is per client, because llm_calls has row-level security: nobody can add up all
clients. The spending limit in the provider's console covers the total.
"""

from collections.abc import Sequence
from decimal import Decimal
from uuid import UUID

import structlog
from sqlalchemy import ColumnElement, Engine, func, insert, select, text, update
from sqlalchemy.orm import Session

from mizan import jobs
from mizan.ai import Ai
from mizan.db import scope_to_org
from mizan.external import Outcome
from mizan.extraction.read import SavedAnswer, prompt_version
from mizan.jobs import ClaimedJob
from mizan.llm import LLMRequest, LLMResult
from mizan.models import ExtractionRun, LlmCall
from mizan.prices import PRICES_VERSION, cost


class BudgetExceeded(Exception):
    """The call could cost more than is left. It wasn't made."""


# One at a time for each client, so two workers can't both spend the last of the budget.
_LOCK = text("SELECT pg_advisory_xact_lock(hashtextextended('ai-budget:' || :org_id, 0))")

_TODAY = text("date_trunc('day', now() AT TIME ZONE 'Asia/Kolkata') AT TIME ZONE 'Asia/Kolkata'")


class DbLedger:
    """For one job. Every row is saved in a transaction of its own, before the next step."""

    def __init__(
        self, engine: Engine, job: ClaimedJob, document_id: UUID, doc_type: str, ai: Ai
    ) -> None:
        self._engine, self._job, self._ai = engine, job, ai
        self._document_id, self._doc_type = document_id, doc_type

    def _session(self) -> Session:
        db = Session(self._engine)
        scope_to_org(db, self._job.org_id)
        return db

    def reserve(self, request: LLMRequest, worst: Decimal) -> UUID:
        """The worst case counts at once, and stays if the worker dies or no answer comes."""
        provider = self._ai.provider
        with self._session() as db, db.begin():
            db.execute(_LOCK, {"org_id": str(self._job.org_id)})
            document = _spent(db, LlmCall.document_id == self._document_id)
            today = _spent(db, LlmCall.created_at >= _TODAY)
            if document + worst > self._ai.document_budget or today + worst > self._ai.daily_budget:
                raise BudgetExceeded
            return db.execute(
                insert(LlmCall)
                .values(
                    document_id=self._document_id,
                    purpose="extraction",
                    provider=provider.name if provider else "none",
                    model=request.model,
                    prompt_version=prompt_version(),
                    status="started",
                    cost_usd=worst,
                    is_worst_case=True,
                    price_version=PRICES_VERSION,
                    request_id=structlog.contextvars.get_contextvars().get("request_id"),
                )
                .returning(LlmCall.id)
            ).scalar_one()

    def finish(self, call: UUID, request: LLMRequest, outcome: Outcome[LLMResult]) -> None:
        values: dict[str, object] = {"status": outcome.status, "latency_ms": outcome.latency_ms}
        if outcome.result is not None:
            used = outcome.result.input_tokens, outcome.result.output_tokens
            values |= {
                "input_tokens": used[0],
                "output_tokens": used[1],
                "cost_usd": cost(request.model, *used),
                "is_worst_case": False,
            }
        elif not outcome.billed:
            values |= {"cost_usd": Decimal(0), "is_worst_case": False}
        with self._session() as db, db.begin():
            db.execute(update(LlmCall).where(LlmCall.id == call).values(**values))

    def answers(self, key: str) -> Sequence[SavedAnswer]:
        with self._session() as db:
            return [
                SavedAnswer(LLMResult(run.answer, run.stop_reason, 0, 0), run.problems)
                for run in db.scalars(
                    select(ExtractionRun)
                    .where(
                        ExtractionRun.document_id == self._document_id,
                        ExtractionRun.input_hash == key,
                    )
                    .order_by(ExtractionRun.created_at, ExtractionRun.id)
                )
            ]

    def save(self, call: UUID, key: str, answer: SavedAnswer) -> None:
        with self._session() as db, db.begin():
            jobs.hold(db, self._job)
            db.add(
                ExtractionRun(
                    document_id=self._document_id,
                    llm_call_id=call,
                    doc_type=self._doc_type,
                    model=self._ai.model,
                    prompt_version=prompt_version(),
                    input_hash=key,
                    stop_reason=answer.result.stop_reason,
                    answer=answer.result.text.replace("\x00", ""),
                    problems=answer.problems,
                )
            )


def _spent(db: Session, which: ColumnElement[bool]) -> Decimal:
    total = db.scalar(select(func.coalesce(func.sum(LlmCall.cost_usd), 0)).where(which))
    return Decimal(total or 0)
