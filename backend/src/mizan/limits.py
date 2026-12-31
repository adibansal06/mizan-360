"""The matching limits of a client: the ones in force, and a new version of them
(docs/RECONCILIATION_POLICY.md section 5)."""

import re
from collections.abc import Mapping
from datetime import datetime
from decimal import Decimal
from typing import Annotated, NamedTuple

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy.orm import Session

from mizan import audit, vendors
from mizan.auth import CurrentUser, Principal, require
from mizan.db import Db
from mizan.errors import ApiError, FieldProblem, error_responses
from mizan.models import RuleConfigVersion, User
from mizan.policy import Permission
from mizan.policy_config import active_policy
from mizan.reconciliation import runs

router = APIRouter(prefix="/api/v1/limits", tags=["limits"])

_Value = Annotated[str, StringConstraints(strip_whitespace=True, max_length=20)]


class Limits(BaseModel):
    """Text, never JSON numbers."""

    model_config = ConfigDict(extra="forbid")

    price_pct: _Value = Field(description="Per cent of the order's price, 0 to 10.")
    price_abs: _Value = Field(description="Rupees for each unit. Both price limits must hold.")
    line_abs: _Value = Field(description="Rounding on one line, in rupees, 0 to 10.")
    total_abs: _Value = Field(description="Rounding on the total, in rupees, 0 to 10.")
    qty_tol: _Value = Field(description="Units billed above those accepted, or ordered.")
    dup_amount_pct: _Value = Field(description="Possible duplicates: per cent, 0 to 10.")
    dup_days: _Value = Field(description="Possible duplicates: whole days, 0 to 365.")


class _Rule(NamedTuple):
    decimals: int
    highest: Decimal | None = None
    is_money: bool = False


_RULES: Mapping[str, _Rule] = {
    "price_pct": _Rule(2, Decimal(10)),
    "price_abs": _Rule(2, is_money=True),
    "line_abs": _Rule(2, Decimal(10), is_money=True),
    "total_abs": _Rule(2, Decimal(10), is_money=True),
    "qty_tol": _Rule(4),  # as many as a quantity can have
    "dup_amount_pct": _Rule(2, Decimal(10)),
    "dup_days": _Rule(0, Decimal(365)),
}


def _read(name: str, typed: str) -> tuple[str, str | None]:
    """How it is saved, and what is wrong with it."""
    parts = re.fullmatch(r"([0-9]{1,9})(?:\.([0-9]+))?", typed)
    if parts is None:
        return typed, "not_a_number"
    rule = _RULES[name]
    if len((parts[2] or "").rstrip("0")) > rule.decimals:
        return typed, "too_many_decimals"
    value = Decimal(typed)
    if rule.highest is not None and value > rule.highest:
        return typed, "too_high"
    if rule.is_money:
        return f"{value:.2f}", None
    text = f"{value:f}"
    return (text.rstrip("0").rstrip(".") if "." in text else text.lstrip("0") or "0"), None


class LimitsOut(BaseModel):
    version: int
    limits: Limits
    changed_by: str | None = Field(description="Null for version 1, the standard limits.")
    since: datetime
    reason: str | None
    open_invoices: int = Field(
        description="Every invoice without a final decision. A new version checks them again."
    )


class SavedLimitsOut(LimitsOut):
    checked_again: int = Field(description="How many invoices are being checked again now.")


class LimitsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = Field(ge=1, description="The version that you looked at.")
    limits: Limits
    reason: Annotated[
        str, StringConstraints(strip_whitespace=True, max_length=1000, pattern=r"^[^\x00]*$")
    ] = Field(description="Always required.")
    quantity_confirmed: bool = Field(
        default=False, description="Required if `qty_tol` is above 0: yes, more may be billed."
    )


Reader = Annotated[Principal, Depends(require(Permission.READ_RECORDS))]
Editor = Annotated[Principal, Depends(require(Permission.EDIT_POLICY))]


def _shown(db: Session, policy: RuleConfigVersion) -> LimitsOut:
    author = db.get(User, policy.created_by) if policy.created_by else None
    return LimitsOut(
        version=policy.version, limits=Limits(**policy.params), since=policy.activated_at,
        changed_by=author.display_name if author else None, reason=policy.reason,
        open_invoices=len(runs.open_invoices(db)),
    )  # fmt: skip


@router.get("", summary="Get the matching limits in force", responses=error_responses(401, 403))
def get_limits(db: Db, user: CurrentUser, principal: Reader) -> LimitsOut:
    """Only for a logged-in person."""
    return _shown(db, active_policy(db))


@router.post(
    "",
    status_code=201,
    summary="Save a new version of the matching limits",
    responses=error_responses(401, 403, 409, 422),
)
def save_limits(db: Db, principal: Editor, user: CurrentUser, body: LimitsIn) -> SavedLimitsOut:
    """Only a Finance Manager or an Admin. Old versions never change, and decided invoices keep
    their result. Every open invoice is checked again with the new limits: until then nobody can
    decide about it. So show `open_invoices` before you save.

    409 `limits_changed`: somebody else has saved a newer version, and nothing was overwritten. 422
    `invalid_limits` names each field and its problem: `not_a_number`, `too_many_decimals`,
    `too_high`, `required`, or `nothing_changed`.
    """
    # Decisions and checks take this lock too, so none can use the old limits after this.
    vendors.lock(db, principal.org_id)
    old = active_policy(db)
    if old.version != body.version:
        raise ApiError(
            409, "limits_changed",
            "Somebody has changed the limits in the meantime. Nothing was saved. Look again",
        )  # fmt: skip
    new: dict[str, str] = {}
    problems: list[tuple[str, str]] = []
    for name, typed in body.limits.model_dump().items():
        new[name], problem = _read(name, typed)
        if problem:
            problems.append((name, problem))
    if not body.reason:
        problems.append(("reason", "required"))
    if not problems and Decimal(new["qty_tol"]) > 0 and not body.quantity_confirmed:
        problems.append(("quantity_confirmed", "required"))
    changed = {
        name: {"from": old.params[name], "to": value}
        for name, value in new.items()
        if not problems and Decimal(old.params[name]) != Decimal(value)
    }
    if not problems and not changed:
        problems.append(("limits", "nothing_changed"))
    if problems:
        details = [FieldProblem(field=field, problem=problem) for field, problem in problems]
        raise ApiError(422, "invalid_limits", "Nothing was saved. Look at the fields", None,
                       details)  # fmt: skip

    policy = RuleConfigVersion(
        version=old.version + 1, params=new, is_system_default=False, created_by=user.id,
        reason=body.reason, diff_from_previous=changed,
    )  # fmt: skip
    db.add(policy)
    db.flush()
    checked = runs.check_open_invoices(db, principal.org_id)
    audit.record(
        db, "limits.changed", entity_type="rule_config", entity_id=policy.id,
        org_id=principal.org_id, actor=user,
        before={"version": old.version, "limits": old.params},
        after={"version": policy.version, "limits": new, "checked_again": checked},
    )  # fmt: skip
    db.refresh(policy)
    shown = _shown(db, policy)
    db.commit()
    return SavedLimitsOut(**dict(shown), checked_again=checked)
