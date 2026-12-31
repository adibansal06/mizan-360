"""The job behind Ask Mizan. It writes to `ask_questions` and the call logs, and to nothing else.

Each step is saved before the next call, so the page shows it at once, and a job that starts again
goes on from there. The question, the answer and the parameters are never logged.
"""

from datetime import timedelta
from enum import StrEnum
from uuid import UUID

import structlog
from sqlalchemy import Engine, func, select, update
from sqlalchemy.orm import Session

from mizan import jobs
from mizan.ai import Ai
from mizan.ask import agent
from mizan.ask.agent import Agent, Asked, Cannot, Done, Ending, TookTooLong, Unusable
from mizan.ask.tools import Toolbox, reading
from mizan.embeddings import Embedder
from mizan.external import CallFailed
from mizan.jobs import ClaimedJob, JobFailed
from mizan.listing import INDIA
from mizan.llm_calls import BudgetExceeded, DailyCallsUsed, QuestionLedger
from mizan.models import AskQuestion, User
from mizan.policy import Role
from mizan.search import search

log = structlog.get_logger(__name__)

JOB = jobs.FIRST
LEASE = timedelta(minutes=2)  # one step: a call to the AI, a search and a tool. Then it is renewed
MAX_ATTEMPTS = 2  # a person is waiting


class AskState(StrEnum):
    WAITING = "waiting"  # or running
    ANSWERED = "answered"
    ASKED_BACK = "asked_back"
    CANNOT = "cannot"
    UNUSABLE = "unusable"  # the AI's answers broke the form
    FAILED = "failed"


class AskError(StrEnum):
    AI_UNAVAILABLE = "ai_unavailable"
    AI_NOT_CONFIGURED = "ai_not_configured"
    BUDGET_EXCEEDED = "budget_exceeded"  # of the day, or of this question
    DAILY_QUESTIONS_USED = "daily_questions_used"
    TOOK_TOO_LONG = "took_too_long"
    WORKER_CRASHED = "worker_crashed"
    INTERNAL_ERROR = "internal_error"


def job_key(question: AskQuestion) -> str:
    return f"{JOB}:{question.id}:{question.attempt}"


def answer(db: Session, job: ClaimedJob, *, ai: Ai, embedder: Embedder) -> None:
    row = db.get_one(AskQuestion, UUID(job.payload["question_id"]))
    if row.attempt != job.payload["attempt"] or row.state != AskState.WAITING:
        return
    asked = Asked(
        row.question, Role(db.get_one(User, row.asked_by).role), _earlier(db, row)
    )  # fmt: skip
    done = [Done.model_validate(step) for step in row.steps]
    question_id, asked_at = row.id, row.asked_at
    row.started_at = func.now()
    engine = _engine(db)
    db.commit()  # nothing stays open while the AI thinks

    if ai.provider is None or ai.model is None:
        raise JobFailed(AskError.AI_NOT_CONFIGURED)

    def save(step: Done) -> None:
        jobs.renew(db, job, LEASE)
        steps = [each.model_dump(mode="json", exclude_defaults=True) for each in (*done, step)]
        db.execute(update(AskQuestion).where(AskQuestion.id == question_id).values(steps=steps))
        db.commit()

    running = Agent(
        ai,
        QuestionLedger(
            engine, job.org_id, question_id, asked_at, ai, agent.PURPOSE, agent.prompt_version()
        ),
        Toolbox(
            read=lambda: reading(engine, job.org_id),
            search=lambda question, *, vendor_id, on: search(
                engine, job.org_id, embedder, question, vendor_id=vendor_id, on=on
            ),
            role=asked.role,
            today=asked_at.astimezone(INDIA).date(),
        ),
        asked,
        done=done,
        save=save,
    )
    state, values = AskState.UNUSABLE, {}
    try:
        ending, turn = running.run()
    except Unusable:
        pass
    except TookTooLong:
        raise JobFailed(AskError.TOOK_TOO_LONG) from None
    except DailyCallsUsed:
        raise JobFailed(AskError.DAILY_QUESTIONS_USED) from None
    except BudgetExceeded:
        raise JobFailed(AskError.BUDGET_EXCEEDED) from None
    except CallFailed as exc:
        if exc.kind == "not_authorised":
            raise JobFailed(AskError.AI_NOT_CONFIGURED) from None
        if exc.kind == "daily_limit":
            raise JobFailed(AskError.AI_UNAVAILABLE) from None
        raise
    else:
        state = AskState(ending.state)
        values = {
            "answer": turn.model_dump(mode="json", exclude_none=True),
            "checked": ending.model_dump(mode="json"),
        }
        log.info(
            "asked", state=state, steps=len(running.done), sentences=len(ending.checked.sentences),
            left_out=[b.code for left in ending.checked.left_out for b in left.because],
        )  # fmt: skip
    jobs.hold(db, job)
    db.execute(
        update(AskQuestion)
        .where(AskQuestion.id == question_id)
        .values(
            state=state, finished_at=func.now(), model=ai.model,
            prompt_version=agent.prompt_version(), **values,
        )
    )  # fmt: skip


def _engine(db: Session) -> Engine:
    engine = db.get_bind()
    assert isinstance(engine, Engine)  # noqa: S101 - narrows the type for mypy
    return engine


def _earlier(db: Session, row: AskQuestion) -> list[tuple[str, str]]:
    """Of this conversation, with what the person saw. The oldest first."""
    before = db.scalars(
        select(AskQuestion)
        .where(
            AskQuestion.conversation_id == row.conversation_id,
            AskQuestion.asked_by == row.asked_by,
            AskQuestion.created_at < row.created_at,
            AskQuestion.checked.is_not(None),
        )
        .order_by(AskQuestion.created_at.desc(), AskQuestion.id)
        .limit(agent.MAX_EARLIER)
    ).all()
    return [(each.question, shown(Ending.model_validate(each.checked))) for each in before[::-1]]


_CANNOT = {
    Cannot.READ_ONLY: "Mizan said that only a person can do this.",
    Cannot.NOT_ABOUT_MIZAN: "Mizan said that this isn't about its work.",
    Cannot.NO_TOOL_FOR_THIS: "Mizan said that it can't find this.",
}


def shown(ending: Ending) -> str:
    if ending.asked_back:
        choices = " / ".join(ending.asked_back.choices)
        return f"{ending.asked_back.question} {choices}".strip()
    if ending.cannot:
        return _CANNOT[ending.cannot]
    return " ".join(each.text for each in ending.checked.sentences) or "No sentence."


def give_up(db: Session, job: ClaimedJob, reason: str) -> None:
    """The job ended as failed. The page shows it, with what was found, and Retry."""
    known = reason if reason in set(AskError) else AskError.INTERNAL_ERROR
    marked = db.scalar(
        update(AskQuestion)
        .where(
            AskQuestion.id == UUID(job.payload["question_id"]),
            AskQuestion.attempt == job.payload["attempt"],
        )
        .values(state=AskState.FAILED, error=known, finished_at=func.now())
        .returning(AskQuestion.id)
    )
    if marked is None:
        raise LookupError("no question to mark as failed")
