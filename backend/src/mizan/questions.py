"""Ask Mizan: ask a question, and read the answers of a conversation.

A conversation belongs to the person who started it. For everybody else it doesn't exist. What the
AI wrote was checked by code (mizan.ask.check). The invoices, the numbers, the steps of a help topic
and the card come from the database, and not from the AI.
"""

from collections.abc import Collection, Iterable, Sequence
from datetime import datetime
from decimal import Decimal
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from mizan import audit, jobs, listing
from mizan.ask import job as asking
from mizan.ask.agent import Cannot, Done, Ending
from mizan.ask.blocks import ActionKind, Analysis, Block, Kind, ListFilters, Result, VendorsFound
from mizan.ask.help import HELP, Topic, may, who_may
from mizan.ask.job import AskError, AskState
from mizan.auth import CurrentUser, Principal, require
from mizan.db import Db
from mizan.decisions import Decision
from mizan.errors import ApiError, error_responses
from mizan.listing import INDIA
from mizan.logging import mask_text
from mizan.metrics import Acts, Step, StoppedBy
from mizan.models import Approval, AskQuestion, Invoice, User
from mizan.policy import Permission, Role
from mizan.reconciliation import runs

router = APIRouter(prefix="/api/v1/questions", tags=["ask"])

Asker = Annotated[Principal, Depends(require(Permission.ASK_QUESTIONS))]

MAX_QUESTION = 500
MAX_INVOICES = 10  # under one answer. The link opens the whole list

# What was found stays, and Retry goes on from there. After the others it starts again.
_GOES_ON = frozenset(
    {
        AskError.AI_UNAVAILABLE, AskError.AI_NOT_CONFIGURED, AskError.DAILY_QUESTIONS_USED,
        AskError.WORKER_CRASHED, AskError.INTERNAL_ERROR,
    }
)  # fmt: skip


class QuestionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=MAX_QUESTION, pattern=r"^[^\x00]*$"
        ),
    ] = Field(description="Tax numbers, email addresses and phone numbers are masked.")
    conversation_id: UUID | None = Field(
        default=None, description="Without one, a new conversation starts."
    )


class StepOut(BaseModel):
    said: str = Field(description="What was done, in Mizan's own words.")
    found: str


class AnswerSource(BaseModel):
    """What a sentence comes from, and what a click opens. The link is made by code."""

    id: str = Field(description="Short, and only for this question: `I1`.")
    kind: Kind
    label: str
    filters: ListFilters | None = Field(
        description="The query of `GET /documents` (with `doc_type=invoice`) that gives exactly"
        " the invoices that the sentence speaks of."
    )
    document_id: UUID | None = Field(description="An invoice, or a policy document.")
    heading: str | None = Field(description="Of the policy section.")
    vendor_id: UUID | None


class SentenceOut(BaseModel):
    text: str = Field(description="Plain text. Never show it as HTML or Markdown.")
    sources: list[AnswerSource]


class LastDecision(BaseModel):
    decision: Decision
    decided_by: str
    decided_at: datetime


class InvoiceRow(BaseModel):
    """Read from the database now, and not from the answer."""

    document_id: UUID
    number: str | None
    vendor: str | None
    total: Decimal | None
    currency: str | None
    has_result: bool
    step: Step | None
    acts: Acts | None
    problem: StoppedBy | None
    last_decision: LastDecision | None


class InvoicesOut(BaseModel):
    rows: list[InvoiceRow] = Field(description=f"At most {MAX_INVOICES}.")
    total: int | None = Field(description="Of the whole list. Null: there are only these.")
    filters: ListFilters | None = Field(description="They open the whole list.")


class HelpOut(BaseModel):
    topic: Topic
    title: str
    steps: list[str]
    allowed: bool = Field(description="May this person do it?")
    who_may: str
    page: str = Field(description="The page that the button opens. It does nothing else.")
    button: str


class ActionOut(BaseModel):
    """A card that Mizan has ready. Nothing has happened yet: a person presses its buttons, which
    call the routes of the invoice."""

    kind: ActionKind
    document_id: UUID
    run_id: UUID
    number: str | None
    vendor: str | None
    out_of_date: bool = Field(description="The invoice was checked again since. Show no card.")


class QuestionOut(BaseModel):
    id: UUID
    conversation_id: UUID
    question: str
    state: AskState = Field(
        description="`waiting`: read the conversation again. `unusable`: the AI's answers broke"
        " the form. `cannot`: see `cannot`."
    )
    error: AskError | None = Field(description="Only for `failed`.")
    asked_at: datetime
    started_at: datetime | None = Field(description="Null: it waits behind other work.")
    finished_at: datetime | None
    steps: list[StepOut] = Field(description="Each as soon as it is done.")
    sentences: list[SentenceOut] = Field(
        description="Written by AI, with every number and name filled in by code."
    )
    left_out: int = Field(description="How many sentences the check refused.")
    asked_back: str | None
    choices: list[str]
    cannot: Cannot | None
    invoices: InvoicesOut
    analyses: list[Analysis]
    vendors: VendorsFound | None
    help: HelpOut | None
    action: ActionOut | None
    keyword_only: bool = Field(description="The policies were searched by words, not by meaning.")


class ConversationOut(BaseModel):
    id: UUID
    questions: list[QuestionOut] = Field(description="The oldest first.")


# ---- What is shown under an answer ----


def _show(db: Session, row: AskQuestion, role: Role) -> QuestionOut:
    done = [Done.model_validate(step) for step in row.steps]
    results = [each.result for each in done if each.result]
    ending = Ending.model_validate(row.checked) if row.checked else None
    said = ending.checked.sentences if ending else []
    cited = {id for sentence in said for id in sentence.sources}
    blocks = {block.id: block for result in results for block in result.blocks}

    # Without a sentence there is still what the tools found. A question back shows only choices.
    everything = not said and row.state != AskState.ASKED_BACK
    shown = [each for each in results if everything or cited & {b.id for b in each.blocks}]
    return QuestionOut(
        id=row.id, conversation_id=row.conversation_id, question=row.question,
        state=AskState(row.state), error=AskError(row.error) if row.error else None,
        asked_at=row.asked_at, started_at=row.started_at, finished_at=row.finished_at,
        steps=[StepOut(said=each.said, found=each.found) for each in results],
        sentences=[
            SentenceOut(text=each.text, sources=[_source(blocks[id]) for id in each.sources])
            for each in said
        ],
        left_out=len(ending.checked.left_out) if ending else 0,
        asked_back=ending.asked_back.question if ending and ending.asked_back else None,
        choices=ending.asked_back.choices if ending and ending.asked_back else [],
        cannot=ending.cannot if ending else None,
        invoices=_invoices(db, results, None if everything else cited),
        analyses=[
            each.analysis for each in results
            if each.analysis and (everything or cited & {b.id for b in each.blocks})
        ],
        vendors=next((each.vendors for each in shown[::-1] if each.vendors), None),
        help=_help(results, blocks, cited, role),
        action=_action(db, results),
        keyword_only=any(each.keyword_only for each in results),
    )  # fmt: skip


def _source(block: Block) -> AnswerSource:
    return AnswerSource(
        id=block.id, kind=block.kind, label=block.places[""].words, filters=block.opens,
        document_id=block.document_id, vendor_id=block.vendor_id,
        heading=block.heading if block.kind == "policy" else None,
    )  # fmt: skip


def _invoices(db: Session, results: Sequence[Result], cited: Collection[str] | None) -> InvoicesOut:
    """Those of the sentences, and the rows of a list that a sentence speaks of. `cited` null: all
    that were found."""
    wanted: dict[UUID, None] = {}
    lists = []
    for result in results:
        whole = [
            b for b in result.blocks
            if b.kind == "search" and b.opens and (cited is None or b.id in cited)
        ]  # fmt: skip
        lists += whole
        for block in result.blocks:
            if (
                block.kind == "invoice"
                and block.document_id
                and (whole or cited is None or block.id in cited)
            ):
                wanted[block.document_id] = None
    rows = listing.of(db, list(wanted)[:MAX_INVOICES])
    decisions = _last_decisions(db, [row.document.id for row in rows])
    # Two lists have no link together: each has one beside its sentence.
    only = lists[0].opens if len(lists) == 1 else None
    return InvoicesOut(
        rows=[
            InvoiceRow(
                document_id=row.document.id, number=row.document.document_number,
                vendor=row.vendor, total=row.total, currency=row.currency,
                has_result=row.outcome is not None, step=row.step, acts=row.acts,
                problem=row.problem, last_decision=decisions.get(row.document.id),
            )
            for row in rows
        ],
        total=listing.total(db, _filters(only)) if only and rows else None,
        filters=only,
    )  # fmt: skip


def _filters(link: ListFilters) -> listing.Filters:
    given = link.model_dump(exclude_none=True, exclude={"sort", "problem", "vendor_id"})
    vendor = link.vendor_id
    return listing.Filters(
        doc_type="invoice", problems=tuple(link.problem or ()), **given,
        vendor_id=listing.UNKNOWN_VENDOR if vendor == listing.UNKNOWN_VENDOR
        else UUID(vendor) if vendor else None,
    )  # fmt: skip


def _last_decisions(db: Session, documents: Sequence[UUID]) -> dict[UUID, LastDecision]:
    """The newest one of each, read as for its result."""
    found = db.execute(
        select(Invoice.document_id, Approval, User.display_name)
        .join(Approval, Approval.invoice_id == Invoice.id)
        .join(User, User.id == Approval.decided_by)
        .where(Invoice.document_id.in_(documents))
        .order_by(Approval.created_at, Approval.id)
    )
    return {
        document: LastDecision(
            decision=Decision(row.decision), decided_by=name, decided_at=row.created_at
        )
        for document, row, name in found
    }


def _help(
    results: Iterable[Result], blocks: dict[str, Block], cited: Collection[str], role: Role
) -> HelpOut | None:
    """The topic that was asked for, or else the one that a sentence points to."""
    asked_for = [result.topic for result in results if result.topic]
    pointed_at = [
        Topic(block.heading) for id, block in blocks.items()
        if id in cited and block.kind == "help" and block.heading
    ]  # fmt: skip
    if not (asked_for or pointed_at):
        return None
    topic = (asked_for or pointed_at)[-1]
    found = HELP[topic]
    return HelpOut(
        topic=topic, title=found.title, steps=list(found.steps), allowed=may(role, topic),
        who_may=who_may(found.permission), page=found.page, button=found.button,
    )  # fmt: skip


def _action(db: Session, results: Iterable[Result]) -> ActionOut | None:
    action = next((result.action for result in results if result.action), None)
    if action is None:
        return None
    row = next(iter(listing.of(db, [action.document_id])), None)
    invoice = db.scalar(select(Invoice.id).where(Invoice.document_id == action.document_id))
    newest = runs.current(db, invoice) if invoice else None
    return ActionOut(
        kind=action.kind, document_id=action.document_id, run_id=action.run_id,
        number=row.document.document_number if row else None, vendor=row.vendor if row else None,
        out_of_date=newest is None or newest.id != action.run_id,
    )  # fmt: skip


# ---- The routes ----


def _not_found() -> ApiError:
    return ApiError(404, "not_found", "There is no such question")


def _of_conversation(db: Session, person: User, conversation_id: UUID) -> list[AskQuestion]:
    """Raises 404 also for somebody else's: nobody learns that it exists."""
    rows = db.scalars(
        select(AskQuestion)
        .where(AskQuestion.conversation_id == conversation_id, AskQuestion.asked_by == person.id)
        .order_by(AskQuestion.created_at, AskQuestion.id)
    ).all()
    if not rows:
        raise _not_found()
    return list(rows)


def _waiting() -> ApiError:
    return ApiError(
        409, "question_waiting", "Your last question isn't answered yet. Wait for its answer"
    )


def _start(db: Session, person: User, row: AskQuestion) -> None:
    """Adds the job. The question itself is in no log and in no audit entry."""
    jobs.enqueue(
        db, asking.JOB, {"question_id": str(row.id), "attempt": row.attempt},
        org_id=person.org_id, key=asking.job_key(row), max_attempts=asking.MAX_ATTEMPTS,
    )  # fmt: skip
    audit.record(
        db, "question.asked", entity_type="question", entity_id=row.id, org_id=person.org_id,
        actor=person, after={"conversation_id": str(row.conversation_id), "attempt": row.attempt},
    )  # fmt: skip


@router.post(
    "",
    status_code=202,
    summary="Ask Mizan a question",
    responses=error_responses(401, 403, 404, 409, 422),
)
def ask_question(db: Db, _: Asker, person: CurrentUser, body: QuestionIn) -> QuestionOut:
    """The worker answers it. Read the conversation until `state` isn't `waiting`. The AI can look
    things up, and prepare a card. It can't change, decide or send anything.

    404: the conversation doesn't exist, or belongs to somebody else. 409 `question_waiting`: one
    question at a time in a conversation.
    """
    conversation = body.conversation_id
    if conversation:
        _of_conversation(db, person, conversation)
    row = AskQuestion(
        conversation_id=conversation or uuid4(), asked_by=person.id,
        question=mask_text(body.question), state=AskState.WAITING,
    )  # fmt: skip
    db.add(row)
    try:
        db.flush()
    except IntegrityError:  # the unique index on the waiting one
        db.rollback()
        raise _waiting() from None
    db.refresh(row)
    _start(db, person, row)
    shown = _show(db, row, Role(person.role))
    db.commit()
    return shown


@router.get(
    "/conversations/{conversation_id}",
    summary="Read the questions and answers of one conversation",
    responses=error_responses(401, 403, 404, 422),
)
def get_conversation(
    db: Db, _: Asker, person: CurrentUser, conversation_id: UUID
) -> ConversationOut:
    """Only for the person who asked."""
    rows = _of_conversation(db, person, conversation_id)
    return ConversationOut(
        id=conversation_id, questions=[_show(db, row, Role(person.role)) for row in rows]
    )


@router.post(
    "/{question_id}/retry",
    status_code=202,
    summary="Try a question again that got no answer",
    responses=error_responses(401, 403, 404, 409, 422),
)
def retry_question(db: Db, _: Asker, person: CurrentUser, question_id: UUID) -> QuestionOut:
    """It goes on from what was found, if that was today.

    409: `question_waiting` · `nothing_to_retry` (it has an answer).
    """
    row = db.scalar(
        select(AskQuestion)
        .where(AskQuestion.id == question_id, AskQuestion.asked_by == person.id)
        .with_for_update()
    )
    if row is None:
        raise _not_found()
    if row.state == AskState.WAITING:
        raise _waiting()
    if row.state not in (AskState.FAILED, AskState.UNUSABLE):
        raise ApiError(409, "nothing_to_retry", "This question has an answer")
    now = db.scalars(select(func.now())).one()
    is_today = row.asked_at.astimezone(INDIA).date() == now.astimezone(INDIA).date()
    if row.error not in _GOES_ON or not is_today:
        row.steps = []
    row.attempt += 1
    row.state, row.asked_at = AskState.WAITING, now
    row.error = row.started_at = row.finished_at = None
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise _waiting() from None
    db.refresh(row)
    _start(db, person, row)
    shown = _show(db, row, Role(person.role))
    db.commit()
    return shown
