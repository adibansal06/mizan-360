"""An index to find the last decision about an invoice, for Home and the list.

Revision ID: 0022
Revises: 0021
"""

from alembic import op

revision: str = "0022"
down_revision: str | None = "0021"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_index(
        op.f("ix_approvals_org_id_invoice_id_created_at"),
        "approvals",
        ["org_id", "invoice_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_approvals_org_id_invoice_id_created_at"), table_name="approvals")
