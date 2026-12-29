"""Each decision's way into the tracker. None without a decision.

Revision ID: 0017
Revises: 0016
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from mizan.migrations.isolation import isolate

revision: str = "0017"
down_revision: str | None = "0016"
branch_labels: str | None = None
depends_on: str | None = None

TABLE = "sheet_sync_records"
STATUSES = (
    "'queued', 'written', 'failed', 'conflict', 'row_missing', 'left_out', 'paused',"
    " 'needs_reconnect', 'superseded'"
)
CHOICES = "'keep_tracker', 'use_mizan', 'leave_out', 'add_again'"


def upgrade() -> None:
    op.create_unique_constraint(
        op.f("uq_approvals_org_id_case_id_id"), "approvals", ["org_id", "case_id", "id"]
    )
    op.create_table(
        TABLE,
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("connection_id", sa.Uuid(), nullable=False),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("decision_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.Text(), server_default="queued", nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("attempt", sa.Integer(), server_default="1", nullable=False),
        sa.Column("conflicts", postgresql.JSONB(), nullable=True),
        sa.Column("choice", sa.Text(), nullable=True),
        sa.Column("written_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(f"status IN ({STATUSES})", name=op.f(f"ck_{TABLE}_status")),
        sa.CheckConstraint(f"choice IN ({CHOICES})", name=op.f(f"ck_{TABLE}_choice")),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{TABLE}")),
    )
    isolate(TABLE)
    op.create_foreign_key(
        op.f(f"fk_{TABLE}_org_id_connection_id_tracker_connections"), TABLE, "tracker_connections",
        ["org_id", "connection_id"], ["org_id", "id"],
    )  # fmt: skip
    op.create_foreign_key(
        op.f(f"fk_{TABLE}_decision"), TABLE, "approvals",
        ["org_id", "case_id", "decision_id"], ["org_id", "case_id", "id"],
    )  # fmt: skip
    op.create_unique_constraint(
        op.f(f"uq_{TABLE}_org_id_connection_id_decision_id"), TABLE,
        ["org_id", "connection_id", "decision_id"],
    )  # fmt: skip
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON {TABLE} TO mizan_app")


def downgrade() -> None:
    op.drop_table(TABLE)
    op.drop_constraint(op.f("uq_approvals_org_id_case_id_id"), "approvals")
