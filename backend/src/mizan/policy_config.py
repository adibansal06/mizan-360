"""Each client's matching policy: versions that are never changed.

The matching code (mizan.reconciliation.engine) contains no limit. It gets one of these.
"""

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from mizan.models import RuleConfigVersion

# What a new client starts with: docs/RECONCILIATION_POLICY.md section 3. Text, never JSON numbers.
DEFAULT_POLICY = {
    "price_pct": "1",
    "price_abs": "50.00",
    "line_abs": "1.00",
    "total_abs": "1.00",
    "qty_tol": "0",
    "dup_amount_pct": "1",
    "dup_days": "7",
}


class NoPolicy(LookupError):
    """The client has no policy, so nothing can be matched. We never fall back to the defaults."""


def add_default_policy(db: Session) -> None:
    """Version 1 for the session's client, if it has none."""
    db.execute(
        insert(RuleConfigVersion)
        .values(version=1, params=DEFAULT_POLICY, is_system_default=True)
        .on_conflict_do_nothing(index_elements=["org_id", "version"])
    )


def active_policy(db: Session) -> RuleConfigVersion:
    latest = select(RuleConfigVersion).order_by(RuleConfigVersion.version.desc()).limit(1)
    policy = db.scalar(latest)
    if policy is None:
        raise NoPolicy
    return policy
