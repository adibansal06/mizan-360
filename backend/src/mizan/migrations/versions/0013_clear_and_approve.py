"""Clearing and approving, with the amount. The database checks what one row can show.

Revision ID: 0013
Revises: 0012
"""

import sqlalchemy as sa
from alembic import op

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | None = None
depends_on: str | None = None

_CHECKS = {
    "decision": "decision IN ('cleared', 'approve_as_invoiced', 'approve_with_adjustment', 'hold',"
    " 'reject')",
    "outcome": "CASE WHEN decision = 'cleared' THEN outcome IN ('MATCHED',"
    " 'MATCHED_WITHIN_TOLERANCE') WHEN decision IN ('approve_as_invoiced',"
    " 'approve_with_adjustment') THEN outcome IN ('MISMATCH', 'INCOMPLETE', 'NEEDS_REVIEW')"
    " ELSE true END",
    "reason": "decision IN ('cleared', 'approve_with_adjustment')"
    " OR btrim(coalesce(reason, '')) <> ''",
    "amount": "CASE WHEN decision IN ('hold', 'reject')"
    " THEN approved_amount IS NULL AND invoice_total IS NULL"
    " WHEN decision = 'approve_with_adjustment' THEN coalesce(approved_amount > 0"
    " AND approved_amount <= invoice_total AND approved_amount = round(approved_amount, 2), false)"
    " ELSE coalesce(approved_amount > 0 AND approved_amount = invoice_total, false) END",
    "adjustment": "CASE WHEN decision = 'approve_with_adjustment'"
    " THEN coalesce(reason_code IN ('qty_short_received', 'price_above_po',"
    " 'awaiting_credit_note', 'other') AND btrim(basis) <> '', false)"
    " ELSE reason_code IS NULL AND basis IS NULL END",
}
_OLD_LINK = "fk_approvals_org_id_invoice_id_run_id_reconciliation_runs"
_LINK = "fk_approvals_run_and_outcome"
_OLD_KEY = "uq_reconciliation_runs_org_id_invoice_id_id"
_KEY = "uq_reconciliation_runs_org_id_invoice_id_id_outcome"


def upgrade() -> None:
    for name in ("outcome", "reason_code", "basis"):
        op.add_column("approvals", sa.Column(name, sa.Text(), nullable=True))
    for name in ("invoice_total", "approved_amount"):
        op.add_column("approvals", sa.Column(name, sa.Numeric(), nullable=True))
    op.execute(
        "UPDATE approvals SET outcome = reconciliation_runs.outcome FROM reconciliation_runs"
        " WHERE reconciliation_runs.id = approvals.run_id"
    )
    op.alter_column("approvals", "outcome", nullable=False)
    op.alter_column("approvals", "reason", nullable=True)
    # A decision links to its result together with the outcome, so the checks can trust it.
    op.drop_constraint(op.f(_OLD_LINK), "approvals")
    op.drop_constraint(op.f(_OLD_KEY), "reconciliation_runs")
    op.create_unique_constraint(
        op.f(_KEY), "reconciliation_runs", ["org_id", "invoice_id", "id", "outcome"]
    )
    op.create_foreign_key(
        op.f(_LINK), "approvals", "reconciliation_runs",
        ["org_id", "invoice_id", "run_id", "outcome"], ["org_id", "invoice_id", "id", "outcome"],
    )  # fmt: skip
    for name in ("decision", "reason"):
        op.drop_constraint(op.f(f"ck_approvals_{name}"), "approvals")
    for name, rule in _CHECKS.items():
        op.create_check_constraint(op.f(f"ck_approvals_{name}"), "approvals", rule)


def downgrade() -> None:
    """Stops at the old check if an invoice is cleared or approved: that is never thrown away."""
    for name in _CHECKS:
        op.drop_constraint(op.f(f"ck_approvals_{name}"), "approvals")
    op.create_check_constraint(
        op.f("ck_approvals_decision"), "approvals", "decision IN ('hold', 'reject')"
    )
    op.create_check_constraint(op.f("ck_approvals_reason"), "approvals", "btrim(reason) <> ''")
    op.drop_constraint(op.f(_LINK), "approvals")
    op.drop_constraint(op.f(_KEY), "reconciliation_runs")
    op.create_unique_constraint(
        op.f(_OLD_KEY), "reconciliation_runs", ["org_id", "invoice_id", "id"]
    )
    op.create_foreign_key(
        op.f(_OLD_LINK), "approvals", "reconciliation_runs",
        ["org_id", "invoice_id", "run_id"], ["org_id", "invoice_id", "id"],
    )  # fmt: skip
    op.alter_column("approvals", "reason", nullable=False)
    for name in ("outcome", "reason_code", "basis", "invoice_total", "approved_amount"):
        op.drop_column("approvals", name)
