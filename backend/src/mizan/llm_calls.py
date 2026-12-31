"""What the AI may cost, and what it did cost (PRODUCT_REQUIREMENTS §3b, G4).

The daily budget is per client, because llm_calls has row-level security: nobody can add up all
clients. The spending limit in the provider's console covers the total.
"""

from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal
from uuid import UUID

import structlog
from sqlalchemy import ColumnElement, DateTime, Engine, func, insert, select, text, update
from sqlalchemy.orm import Session

from mizan import jobs
from mizan.ai import Ai
from mizan.db import scope_to_org
from mizan.external import Outcome
from mizan.extraction.read import SavedAnswer, prompt_version
from mizan.jobs import ClaimedJob
from mizan.llm import LLMRequest, LLMResult
from mizan.models import EmbeddingCall, ExtractionRun, LlmCall
from mizan.prices import PRICES_VERSION, cost


class BudgetExceeded(Exception):
    """The call could cost more than is left. It wasn't made."""


class DailyCallsUsed(BudgetExceeded):
    """This client has asked Ask Mizan enough for today. Reading documents goes on."""


# One at a time for each client, so two workers can't both spend the last of the budget.
_LOCK = text("SELECT pg_advisory_xact_lock(hashtextextended('ai-budget:' || :org_id, 0))")

QUESTION_BUDGET = Decimal("0.05")  # US dollars, for one question to Ask Mizan

TODAY = func.date_trunc("day", func.now(), "Asia/Kolkata", type_=DateTime(timezone=True))


class CallLedger:
    """For one job: what it may spend, and a row for each call. Every row is saved in a transaction
    of its own, before the next step."""

    def __init__(
        self, engine: Engine, org_id: UUID, document_id: UUID | None, ai: Ai, purpose: str,
        prompt: str,
    ) -> None:  # fmt: skip
        self._engine, self._org_id, self._document_id = engine, org_id, document_id
        self._ai, self._purpose, self._prompt = ai, purpose, prompt

    def _session(self) -> Session:
        db = Session(self._engine)
        scope_to_org(db, self._org_id)
        return db

    def reserve(self, request: LLMRequest, worst: Decimal) -> UUID:
        """The worst case counts at once, and stays if the worker dies or no answer comes."""
        provider = self._ai.provider
        with self._session() as db, db.begin():
            self._check(db, worst)
            return db.execute(
                insert(LlmCall)
                .values(
                    **self._about(),
                    purpose=self._purpose,
                    provider=provider.name if provider else "none",
                    model=request.model,
                    prompt_version=self._prompt,
                    status="started",
                    cost_usd=worst,
                    is_worst_case=True,
                    price_version=PRICES_VERSION,
                    request_id=structlog.contextvars.get_contextvars().get("request_id"),
                )
                .returning(LlmCall.id)
            ).scalar_one()

    def _check(self, db: Session, worst: Decimal) -> None:
        """Raises BudgetExceeded. It keeps the lock until the call is saved."""
        check_budget(
            db, self._org_id, worst, self._ai.daily_budget,
            self._ai.document_budget, self._document_id,
        )  # fmt: skip

    def _about(self) -> dict[str, UUID | None]:
        return {"document_id": self._document_id}

    def finish(self, call: UUID, request: LLMRequest, outcome: Outcome[LLMResult]) -> None:
        """Cached tokens cost less, but count in full here: never less than the real cost."""
        values: dict[str, object] = {"status": outcome.status, "latency_ms": outcome.latency_ms}
        if outcome.result is not None:
            used = outcome.result.input_tokens, outcome.result.output_tokens
            values |= {
                "input_tokens": used[0],
                "output_tokens": used[1],
                "cached_tokens": outcome.result.cached_tokens,
                "cost_usd": cost(request.model, *used),
                "is_worst_case": False,
            }
        elif not outcome.billed:
            values |= {"cost_usd": Decimal(0), "is_worst_case": False}
        with self._session() as db, db.begin():
            db.execute(update(LlmCall).where(LlmCall.id == call).values(**values))


class QuestionLedger(CallLedger):
    """For one question to Ask Mizan. It has a limit of its own, and so have all questions of a
    day: they must never stop the reading of documents."""

    def __init__(
        self, engine: Engine, org_id: UUID, question_id: UUID, asked_at: datetime, ai: Ai,
        purpose: str, prompt: str,
    ) -> None:  # fmt: skip
        super().__init__(engine, org_id, None, ai, purpose, prompt)
        self._question_id, self._asked_at = question_id, asked_at

    def _check(self, db: Session, worst: Decimal) -> None:
        super()._check(db, worst)
        today = select(func.count()).where(
            LlmCall.purpose == self._purpose, LlmCall.created_at >= TODAY
        )
        if (db.scalar(today) or 0) >= self._ai.ask_daily_calls:
            raise DailyCallsUsed
        for_it = select(func.sum(LlmCall.cost_usd)).where(
            LlmCall.question_id == self._question_id, LlmCall.created_at >= self._asked_at
        )
        if (db.scalar(for_it) or Decimal(0)) + worst > QUESTION_BUDGET:
            raise BudgetExceeded

    def _about(self) -> dict[str, UUID | None]:
        return {"question_id": self._question_id}


class DbLedger(CallLedger):
    """For reading one document. It also keeps the answers, so a job that starts again goes on."""

    def __init__(
        self, engine: Engine, job: ClaimedJob, document_id: UUID, doc_type: str, ai: Ai
    ) -> None:
        super().__init__(engine, job.org_id, document_id, ai, "extraction", prompt_version())
        self._job, self._doc_type = job, doc_type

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


def check_budget(
    db: Session,
    org_id: UUID,
    worst: Decimal,
    daily_budget: Decimal,
    document_budget: Decimal,
    document_id: UUID | None = None,
) -> None:
    """Raises BudgetExceeded. Reading and embedding share one budget. The caller saves the call in
    the same transaction, which holds the lock."""
    db.execute(_LOCK, {"org_id": str(org_id)})
    if spent_today(db) + worst > daily_budget:
        raise BudgetExceeded
    if document_id is not None:
        for_it = _spent(
            db, LlmCall.document_id == document_id, EmbeddingCall.document_id == document_id
        )
        if for_it + worst > document_budget:
            raise BudgetExceeded


def spent_today(db: Session) -> Decimal:
    """This client's, since midnight in India, with the highest cost of a call without an answer."""
    return _spent(db, LlmCall.created_at >= TODAY, EmbeddingCall.created_at >= TODAY)


def _spent(db: Session, llm: ColumnElement[bool], embedding: ColumnElement[bool]) -> Decimal:
    reading = db.scalar(select(func.sum(LlmCall.cost_usd)).where(llm))
    searching = db.scalar(select(func.sum(EmbeddingCall.cost_usd)).where(embedding))
    return Decimal(reading or 0) + Decimal(searching or 0)
