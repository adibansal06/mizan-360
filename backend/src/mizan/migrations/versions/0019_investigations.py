"""The AI's explanations of results, and the tokens that a provider had cached.

Revision ID: 0019
Revises: 0018
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from mizan.migrations.isolation import isolate

revision: str = "0019"
down_revision: str | None = "0018"
branch_labels: str | None = None
depends_on: str | None = None

_LINKS = {"invoice_id": "invoices", "run_id": "reconciliation_runs", "asked_by": "users"}


def upgrade() -> None:
    op.add_column("llm_calls", sa.Column("cached_tokens", sa.Integer(), nullable=True))
    op.create_table(
        "investigations",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("invoice_id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("attempt", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("evidence", postgresql.JSONB(none_as_null=True), nullable=True),
        sa.Column("answer", postgresql.JSONB(none_as_null=True), nullable=True),
        sa.Column("checked", postgresql.JSONB(none_as_null=True), nullable=True),
        sa.Column("keyword_only", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("model", sa.Text(), nullable=True),
        sa.Column("prompt_version", sa.Text(), nullable=True),
        sa.Column("asked_by", sa.Uuid(), nullable=True),
        sa.Column(
            "asked_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "state IN ('waiting', 'done', 'insufficient_evidence', 'unusable', 'failed')",
            name=op.f("ck_investigations_state"),
        ),
        sa.CheckConstraint(
            "(state = 'failed') = (error IS NOT NULL)", name=op.f("ck_investigations_error")
        ),
        sa.CheckConstraint(
            "(state = 'waiting') = (finished_at IS NULL)",
            name=op.f("ck_investigations_finished_at"),
        ),
        sa.CheckConstraint(
            "state NOT IN ('done', 'unusable') OR (evidence IS NOT NULL AND answer IS NOT NULL"
            " AND checked IS NOT NULL AND model IS NOT NULL AND prompt_version IS NOT NULL)",
            name=op.f("ck_investigations_answer"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_investigations")),
    )
    isolate("investigations")
    for column, target in _LINKS.items():
        op.create_foreign_key(
            op.f(f"fk_investigations_org_id_{column}_{target}"), "investigations", target,
            ["org_id", column], ["org_id", "id"],
        )  # fmt: skip
    op.create_unique_constraint(
        op.f("uq_investigations_org_id_run_id"), "investigations", ["org_id", "run_id"]
    )
    op.create_index(
        op.f("ix_investigations_org_id_invoice_id"), "investigations", ["org_id", "invoice_id"]
    )
    op.execute("GRANT SELECT, INSERT, UPDATE ON investigations TO mizan_app")


def downgrade() -> None:
    op.drop_table("investigations")
    op.drop_column("llm_calls", "cached_tokens")
