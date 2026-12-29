"""Who may decide what about an invoice (policy, section 6). These rules are nowhere else: the
endpoint applies them, and the screen shows what `refusals` says.

The database checks what one row can show (models.APPROVAL_RULES).
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from mizan import records
from mizan.models import Approval, Discrepancy, Document, Invoice, ReconciliationRun, User, Vendor
from mizan.policy import Permission, Role, is_allowed
from mizan.reconciliation import runs
from mizan.reconciliation.engine import cents


class Decision(StrEnum):
    CLEARED = "cleared"
    APPROVE_AS_INVOICED = "approve_as_invoiced"
    APPROVE_WITH_ADJUSTMENT = "approve_with_adjustment"
    HOLD = "hold"
    REJECT = "reject"


PAYS = frozenset({Decision.CLEARED, Decision.APPROVE_AS_INVOICED, Decision.APPROVE_WITH_ADJUSTMENT})
_MATCHED = ("MATCHED", "MATCHED_WITHIN_TOLERANCE")


@dataclass(frozen=True)
class Refusal:
    status: int
    code: str
    why: str  # and who can do it instead


def last_of(db: Session, invoice_id: UUID) -> Approval | None:
    return db.scalar(
        select(Approval)
        .where(Approval.invoice_id == invoice_id)
        .order_by(Approval.created_at.desc(), Approval.id.desc())
        .limit(1)
    )


def refusals(
    db: Session, user: User, invoice: Invoice, run: ReconciliationRun
) -> dict[Decision, Refusal | None]:
    """What this person may decide about this result. Null: they may. Empty: the last decision was
    final, so nobody can decide any more."""
    last = last_of(db, invoice.id)
    if last and last.decision != Decision.HOLD:
        return {}
    role = Role(user.role)
    if not is_allowed(role, Permission.CLEAR_MATCHED):
        nobody = _forbidden(
            "Your role can't decide about invoices. An AP Executive or a Finance Manager can"
        )
        return dict.fromkeys(Decision, nobody)
    decides_held = is_allowed(role, Permission.DECIDE_HELD)
    is_on_hold = last is not None
    duties = _separation_of_duties(db, user, invoice, run, is_on_hold)

    def approve() -> Refusal | None:
        if not decides_held:
            return _forbidden("Only a Finance Manager can approve an invoice that doesn't match")
        return _not_approvable(db, invoice, run) or duties

    def clear() -> Refusal | None:
        if run.outcome not in _MATCHED:
            return Refusal(
                409, "not_matched",
                "Only an invoice that matches can be cleared. A Finance Manager can approve, hold"
                " or reject this one",
            )  # fmt: skip
        if is_on_hold and not decides_held:
            return Refusal(
                403, "on_hold",
                "A Finance Manager has put this invoice on hold, so only a Finance Manager can"
                " clear it",
            )  # fmt: skip
        return _no_total(invoice) or duties

    held = None if decides_held else _forbidden("Only a Finance Manager can hold or reject")
    again = Refusal(409, "already_on_hold", "This invoice is already on hold")
    return {
        Decision.CLEARED: clear(),
        Decision.APPROVE_AS_INVOICED: approve(),
        Decision.APPROVE_WITH_ADJUSTMENT: approve(),
        Decision.HOLD: held or (again if last and last.run_id == run.id else None),
        Decision.REJECT: held,
    }


def _forbidden(why: str) -> Refusal:
    return Refusal(403, "forbidden", why)


def _no_total(invoice: Invoice) -> Refusal | None:
    if invoice.grand_total is not None and invoice.grand_total > 0:
        return None
    return Refusal(
        409, "no_total",
        "Nobody can say what would be paid, because the grand total is missing or isn't more than"
        " 0. Correct it on the document first",
    )  # fmt: skip


def _not_approvable(db: Session, invoice: Invoice, run: ReconciliationRun) -> Refusal | None:
    if run.outcome in _MATCHED:
        return Refusal(409, "already_matches", "This invoice matches, so it is cleared instead")
    reasons = runs.reasons_of(db, run.id)
    is_copy = any(
        reason.rule_id == "DUPLICATE_HARD" and reason.code != "value_needed" for reason in reasons
    )
    duplicate = Refusal(
        409, "must_be_solved",
        "This is a duplicate of another invoice, so nobody can approve it. Reject it, or correct"
        " the number or date if one was read wrongly",
    )  # fmt: skip
    if is_copy and run.outcome == "HOLD":
        return duplicate
    # Its quantities would never count on the order, so the same goods could be paid again. A person
    # can't add a line, and Mizan reads a document again only if reading it failed.
    if any(reason.code == "no_lines" for reason in reasons):
        return Refusal(
            409, "must_be_checked",
            "No line was read from this invoice, so nobody can approve it: its quantities would"
            " never count on the order. Reject it and upload a better copy, such as a clearer scan",
        )  # fmt: skip
    # Before the rest: a wrong number hides a duplicate, and a wrong total would be paid.
    if fields := records.uncertain_critical_fields(db, invoice):
        return Refusal(
            409, "must_be_checked",
            f"Missing or not certain on this invoice: {', '.join(fields)}. Someone must check"
            f" {'these' if len(fields) > 1 else 'this'} on the document first, and another person"
            " must then approve",
        )  # fmt: skip
    if is_copy:  # not on HOLD, because the other invoice's number or date isn't certain
        return duplicate
    if run.outcome == "HOLD":
        return Refusal(
            409, "must_be_solved",
            "No order was found for this invoice, so nobody can approve it yet. Upload the order,"
            " or correct the order number",
        )  # fmt: skip
    if not run.snapshot.get("vendor_confirmed"):
        return Refusal(
            409, "vendor_unconfirmed",
            "Nobody can approve this until a Finance Manager has confirmed the vendor",
        )  # fmt: skip
    return _no_total(invoice)


# ---- Separation of duties: two people for every payment that rests on a person's word ----


def _separation_of_duties(
    db: Session, user: User, invoice: Invoice, run: ReconciliationRun, is_on_hold: bool
) -> Refusal | None:
    used = runs.used_by(db, invoice)
    own = [r for r in used if not isinstance(r, Invoice) or r.id == invoice.id]  # no earlier ones
    changed = {record.id: records.who_changed_the_result(db, record) for record in used}
    settled = {record.id: records.who_settled_critical_fields(db, record) for record in own}
    changers = set[UUID]().union(*changed.values())
    # Could any AP Executive do it?
    clerk_can = run.outcome in _MATCHED and not changers and not is_on_hold
    is_clerk = not is_allowed(Role(user.role), Permission.DECIDE_HELD)
    someone_else = {
        (True, True): "Another AP Executive or a Finance Manager can",
        (True, False): "A Finance Manager who didn't do that can",
        (False, True): "An AP Executive or another Finance Manager can",
        (False, False): "Another Finance Manager can",
    }[is_clerk, clerk_can]

    mine = [
        record for record in used
        if user.id in changed[record.id] or user.id in settled.get(record.id, ())
    ]  # fmt: skip
    if mine:
        where = " and ".join(dict.fromkeys(_name(record, invoice) for record in mine))
        return Refusal(
            403, "corrected_by_you",
            f"You corrected or confirmed an important value on {where}, so someone else must"
            f" decide. {someone_else}",
        )  # fmt: skip
    if changers and is_clerk:
        people = db.scalars(
            select(User.display_name).where(User.id.in_(changers)).order_by(User.display_name)
        )
        return Refusal(
            403, "changed_by_a_person",
            f"This result rests on an important value that was changed by {', '.join(people)}."
            " A Finance Manager who didn't change it can decide",
        )  # fmt: skip
    vendor = db.scalar(
        select(Vendor)
        .join(Document, Document.vendor_id == Vendor.id)
        .where(Document.id == invoice.document_id)
    )
    if vendor and vendor.confirmed_by == user.id and not runs.has_paid(db, vendor.id):
        return Refusal(
            403, "vendor_confirmed_by_you",
            "You confirmed this vendor, and none of its invoices has been cleared or approved yet,"
            f" so someone else must decide about the first one. {someone_else}",
        )  # fmt: skip
    return None


def _name(record: records.Record, invoice: Invoice) -> str:
    if isinstance(record, Invoice):
        return "this invoice" if record.id == invoice.id else "an earlier invoice"
    return "its order" if record.__tablename__ == "purchase_orders" else "its receipt"


# ---- What a person sends ----


def problems_of(
    decision: Decision, invoice: Invoice, values: Mapping[str, str | None]
) -> list[tuple[str, str]]:
    """What is missing or wrong. `values`: reason, approved_amount, reason_code, basis."""
    adjusts = decision is Decision.APPROVE_WITH_ADJUSTMENT
    only_adjusting = ("approved_amount", "reason_code", "basis")
    needed = only_adjusting if adjusts else () if decision is Decision.CLEARED else ("reason",)
    found = [(name, "required") for name in needed if not values[name]]
    if not adjusts:
        found += [(name, "not_expected") for name in only_adjusting if values[name] is not None]
    elif amount := values["approved_amount"]:
        if Decimal(amount) <= 0:
            found.append(("approved_amount", "not_positive"))
        elif invoice.grand_total is not None and Decimal(amount) > invoice.grand_total:
            found.append(("approved_amount", "too_much"))
    return found


# ---- For information only ----


def proposed_difference(db: Session, run: ReconciliationRun) -> Decimal | None:
    """What was billed above the order's prices and the quantities received or ordered, before tax.
    Never a payable amount, and never saved as one. Null: nothing, or it can't be said."""
    reasons = runs.reasons_of(db, run.id)
    if any(reason.code == "line_split" for reason in reasons):
        return None  # the same excess stands on several lines
    lines = {line.line: line for line in runs.lines_of(db, run.id)}
    total = Decimal(0)
    for reason in _mismatches(reasons):
        line = lines.get(reason.line or 0)
        if line is None or line.order_price is None or line.invoiced is None:
            return None
        if reason.rule_id == "PRICE_VARIANCE":
            above = (line.invoice_price or line.order_price) - line.order_price
            total += max(above, Decimal(0)) * line.invoiced
        else:  # no more than this invoice bills
            total += min(reason.difference or Decimal(0), line.invoiced) * line.order_price
    return cents(total) if total > 0 else None


def _mismatches(reasons: Sequence[Discrepancy]) -> list[Discrepancy]:
    rules = ("PRICE_VARIANCE", "QTY_VS_RECEIVED", "QTY_VS_ORDERED")
    return [r for r in reasons if r.outcome == "MISMATCH" and r.rule_id in rules]
