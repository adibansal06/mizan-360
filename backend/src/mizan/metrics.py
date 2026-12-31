"""Who acts next: every invoice has exactly one next step, and it is decided here and nowhere else.

Home counts it, the list filters by it and the invoice page shows it. It is one SQL expression, so
each number on Home is the length of the list behind it. It speaks of roles, never of one person:
who may not decide because they corrected a value is checked on the invoice (mizan.decisions).
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from functools import cache
from typing import Any
from uuid import UUID

from sqlalchemy import (
    ColumnElement,
    Select,
    Subquery,
    Text,
    and_,
    any_,
    case,
    func,
    literal,
    or_,
    select,
    true,
)
from sqlalchemy.dialects.postgresql import ARRAY, aggregate_order_by
from sqlalchemy.orm import Session

from mizan.models import (
    Approval,
    Case,
    Discrepancy,
    Document,
    EmailMessage,
    Invoice,
    ReconciliationRun,
)
from mizan.policy import Role

type Rows = Select[*tuple[Any, ...]]


class Step(StrEnum):
    CHECK_VALUES = "check_values"
    CLEAR = "clear"
    MISSING_DOCUMENT = "missing_document"
    UNREAD = "unread"
    DECIDE = "decide"
    CONFIRM_VENDOR = "confirm_vendor"
    ON_HOLD = "on_hold"
    SUPPLIER = "supplier"
    READING = "reading"
    DECIDED = "decided"


class Acts(StrEnum):
    AP_EXECUTIVE = "ap_executive"
    FINANCE_MANAGER = "finance_manager"
    SUPPLIER = "supplier"
    NOBODY = "nobody"


# In the order in which they are shown.
STEPS_OF: Mapping[Acts, tuple[Step, ...]] = {
    Acts.AP_EXECUTIVE: (Step.CHECK_VALUES, Step.CLEAR, Step.MISSING_DOCUMENT, Step.UNREAD),
    Acts.FINANCE_MANAGER: (Step.DECIDE, Step.CONFIRM_VENDOR, Step.ON_HOLD),
    Acts.SUPPLIER: (Step.SUPPLIER,),
    Acts.NOBODY: (Step.READING, Step.DECIDED),
}
ACTS_FOR: Mapping[Step, Acts] = {step: acts for acts, steps in STEPS_OF.items() for step in steps}
ACTS_OF_ROLE: Mapping[Role, Acts] = {
    Role.CLERK: Acts.AP_EXECUTIVE,
    Role.MANAGER: Acts.FINANCE_MANAGER,
}
# Something is wrong with these, or a person or the supplier has to do something first.
STOPPED = tuple(
    step for step in Step if step not in (Step.READING, Step.UNREAD, Step.CLEAR, Step.DECIDED)
)


class StoppedBy(StrEnum):
    """What stops an invoice. One invoice can have several."""

    VALUE = "value"
    BILLED_ABOVE_ACCEPTED = "billed_above_accepted"
    BILLED_ABOVE_ORDERED = "billed_above_ordered"
    PRICE = "price"
    NO_RECEIPT = "no_receipt"
    NO_ORDER = "no_order"
    NEW_VENDOR = "new_vendor"
    GST_RATE = "gst_rate"
    GST = "gst"
    DUPLICATE = "duplicate"
    SUMS = "sums"
    EXTRA_CHARGE = "extra_charge"
    LINE = "line"
    DOCUMENT_TYPE = "document_type"
    OTHER = "other"


_MATCHED = ("MATCHED", "MATCHED_WITHIN_TOLERANCE")
_CHECK_A_VALUE = (
    "value_needed", "receipt_unclear", "earlier_invoice_unclear", "goods_or_service_unknown",
    "vendor_unknown",
)  # fmt: skip


def _problem() -> ColumnElement[str]:
    """The kind of one reason. The first that fits."""
    rule, code = Discrepancy.rule_id, Discrepancy.code
    kinds: list[tuple[ColumnElement[bool], StoppedBy]] = [
        (or_(rule == "TRUST_GATE", code.in_(_CHECK_A_VALUE)), StoppedBy.VALUE),
        (rule == "QTY_VS_RECEIVED", StoppedBy.BILLED_ABOVE_ACCEPTED),
        (rule == "QTY_VS_ORDERED", StoppedBy.BILLED_ABOVE_ORDERED),
        (rule == "PRICE_VARIANCE", StoppedBy.PRICE),
        (code == "awaiting_receipt", StoppedBy.NO_RECEIPT),
        (code == "awaiting_classification", StoppedBy.NO_ORDER),
        (code == "vendor_unconfirmed", StoppedBy.NEW_VENDOR),
        (code.in_(("tax_rate_mismatch", "tax_rate_not_ordered")), StoppedBy.GST_RATE),
        (rule.in_(("GST_RATE", "GST_HEAD", "GSTIN_VALID")), StoppedBy.GST),
        (rule.in_(("DUPLICATE_HARD", "DUPLICATE_SOFT")), StoppedBy.DUPLICATE),
        (rule.in_(("LINE_ARITHMETIC", "TOTALS")), StoppedBy.SUMS),
        (rule == "EXTRA_CHARGE", StoppedBy.EXTRA_CHARGE),
        (or_(rule == "UNIT", code.in_(("line_unpaired", "line_ambiguous", "line_conflict",
                                       "line_split"))), StoppedBy.LINE),
    ]  # fmt: skip
    return case(*((fits, kind.value) for fits, kind in kinds), else_=StoppedBy.OTHER.value)


def _strings(*values: str) -> ColumnElement[Any]:
    return literal(list(values), ARRAY(Text))


@cache
def next_steps() -> Subquery:
    """One row for each invoice, also one that wasn't read yet: `document_id`, `invoice_id`, `step`,
    `problems` (worst first, a kind can come twice; empty unless the invoice is stopped), `outcome`
    and `decision` (the newest), `order_number`, `total`, `currency`, `total_is_certain`,
    `printed_date` (null unless it is certain) and `waiting_since` (for the supplier). Row-level
    security leaves out every other client's."""
    run = (
        select(
            ReconciliationRun.id,
            ReconciliationRun.outcome,
            ReconciliationRun.snapshot["unsure"].label("unsure"),
        )
        .where(ReconciliationRun.invoice_id == Invoice.id)
        .order_by(ReconciliationRun.run_no.desc())
        .limit(1)
        .lateral("run")
    )
    last = (
        select(Approval.decision)
        .where(Approval.invoice_id == Invoice.id)
        .order_by(Approval.created_at.desc(), Approval.id.desc())
        .limit(1)
        .lateral("last_decision")
    )
    # An email that is queued, being sent, unknown or failed has no `sent_at`.
    email = (
        select(func.max(EmailMessage.sent_at).label("sent_at"))
        .where(EmailMessage.invoice_id == Invoice.id)
        .lateral("email")
    )
    reasons = (
        select(
            func.array_agg(
                aggregate_order_by(_problem(), Discrepancy.position.asc()), type_=ARRAY(Text)
            ).label("problems"),
            func.bool_or(
                and_(Discrepancy.rule_id == "DUPLICATE_HARD", Discrepancy.outcome == "HOLD")
            ).label("is_copy"),
        )
        .where(Discrepancy.run_id == run.c.id, Discrepancy.outcome.not_in(_MATCHED))
        .lateral("reasons")
    )

    matches = run.c.outcome.in_(_MATCHED)
    # Once it matches, for example because the missing goods arrived, nobody waits any more.
    waiting_since = case(
        (and_(Case.status == "open", run.c.outcome.is_not(None), ~matches), email.c.sent_at)
    )

    def is_certain(*names: str) -> ColumnElement[bool]:
        unsure = run.c.unsure.op("?|", is_comparison=True)(_strings(*names))
        return and_(run.c.id.is_not(None), ~func.coalesce(unsure, False))

    def has(problem: StoppedBy) -> ColumnElement[bool]:
        return literal(problem.value) == any_(reasons.c.problems)

    wrong_type = and_(
        Document.detected_type.is_not(None),
        Document.detected_type != Document.doc_type,
        Document.type_chosen_at.is_(None),
    )
    rules: list[tuple[ColumnElement[bool], Step]] = [
        (last.c.decision != "hold", Step.DECIDED),
        (Document.status == "failed", Step.UNREAD),
        (
            or_(
                Document.status.in_(("uploaded", "processing")),
                and_(run.c.id.is_(None), ~wrong_type),
            ),
            Step.READING,
        ),
        (wrong_type, Step.CHECK_VALUES),
        (last.c.decision == "hold", Step.ON_HOLD),
        (waiting_since.is_not(None), Step.SUPPLIER),
        (and_(run.c.outcome == "HOLD", reasons.c.is_copy), Step.DECIDE),
        (has(StoppedBy.VALUE), Step.CHECK_VALUES),
        (has(StoppedBy.NEW_VENDOR), Step.CONFIRM_VENDOR),
        (run.c.outcome.in_(("HOLD", "INCOMPLETE")), Step.MISSING_DOCUMENT),
        (matches, Step.CLEAR),
    ]
    found = (
        select(
            Document.id.label("document_id"),
            Invoice.id.label("invoice_id"),
            case(*((fits, step.value) for fits, step in rules), else_=Step.DECIDE.value).label(
                "step"
            ),
            case((wrong_type, _strings(StoppedBy.DOCUMENT_TYPE.value)), else_=reasons.c.problems)
            .label("all_problems"),
            run.c.outcome,
            last.c.decision,
            Invoice.po_reference.label("order_number"),
            Invoice.grand_total.label("total"),
            Invoice.currency,
            and_(
                Invoice.grand_total.is_not(None), Invoice.currency.is_not(None),
                is_certain("grand_total", "currency"),
            ).label("total_is_certain"),
            case((is_certain("document_date"), Invoice.document_date)).label("printed_date"),
            waiting_since.label("waiting_since"),
        )
        .select_from(Document)
        .outerjoin(Invoice, Invoice.document_id == Document.id)
        .outerjoin(run, true())
        .outerjoin(last, true())
        .outerjoin(email, true())
        .outerjoin(Case, Case.invoice_id == Invoice.id)
        .outerjoin(reasons, true())
        .where(Document.doc_type == "invoice")
        .subquery("known")
    )  # fmt: skip
    shown = [column for column in found.c if column.key != "all_problems"]
    stops = found.c.step.in_([step.value for step in STOPPED])
    problems = case(
        (stops, func.coalesce(found.c.all_problems, _strings())), else_=_strings()
    ).label("problems")
    return select(*shown, problems).subquery("next_steps")


def main_problem(step: Step, problems: Sequence[str]) -> StoppedBy | None:
    """The one that says why it is this step's turn, or else the worst."""
    first = {Step.CHECK_VALUES: StoppedBy.VALUE, Step.CONFIRM_VENDOR: StoppedBy.NEW_VENDOR}.get(
        step
    )
    if first in problems:
        return first
    return StoppedBy(problems[0]) if problems else None


@dataclass(frozen=True)
class NextStep:
    step: Step
    acts: Acts
    waiting_since: datetime | None


def of(db: Session, document_id: UUID) -> NextStep | None:
    """Of one invoice. Null for another document."""
    steps = next_steps()
    row = db.execute(
        select(steps.c.step, steps.c.waiting_since).where(steps.c.document_id == document_id)
    ).one_or_none()
    if row is None:
        return None
    step = Step(row.step)
    return NextStep(step, ACTS_FOR[step], row.waiting_since)


def among(steps: Subquery, wanted: Sequence[Step]) -> ColumnElement[bool]:
    return steps.c.step.in_([step.value for step in wanted])


def count_by_step_and_problems(db: Session) -> list[tuple[Step, frozenset[str], int]]:
    """How many invoices there are of each step with each set of problems."""
    steps = next_steps()
    rows = db.execute(
        select(steps.c.step, steps.c.problems, func.count()).group_by(
            steps.c.step, steps.c.problems
        )
    )
    return [(Step(step), frozenset(problems), count) for step, problems, count in rows]
