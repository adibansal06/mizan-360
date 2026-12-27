"""A person confirms or corrects a value that was read. What was read is never changed.

Revision ID: 0010
Revises: 0009
"""

import sqlalchemy as sa
from alembic import op

from mizan.migrations.isolation import isolate

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | None = None
depends_on: str | None = None

_CHECKS = {
    "action": "action IN ('confirm', 'correct', 'not_printed')",
    "new_value": "(action = 'not_printed') = (new_value IS NULL)"
    " AND (action = 'not_printed') = (found_on_page IS NULL)",
    "confirm": "action <> 'confirm' OR new_value IS NOT DISTINCT FROM old_value",
    "not_printed": "action <> 'not_printed' OR extracted_line_id IS NULL",
    "reason": "CASE WHEN new_value IS DISTINCT FROM old_value"
    " THEN btrim(coalesce(reason, '')) <> '' ELSE true END",
}


def upgrade() -> None:
    op.add_column(
        "documents", sa.Column("version", sa.Integer(), server_default="1", nullable=False)
    )
    op.create_table(
        "field_corrections",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("extracted_line_id", sa.Uuid()),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("old_value", sa.Text()),
        sa.Column("new_value", sa.Text()),
        sa.Column("found_on_page", sa.Boolean()),
        sa.Column("reason", sa.Text()),
        sa.Column("corrected_by", sa.Uuid(), nullable=False),
        sa.Column("document_version", sa.Integer(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_field_corrections")),
        *(
            sa.CheckConstraint(rule, name=op.f(f"ck_field_corrections_{name}"))
            for name, rule in _CHECKS.items()
        ),
    )
    isolate("field_corrections")
    for column, target in (
        ("document_id", "documents"),
        ("run_id", "extraction_runs"),
        ("extracted_line_id", "extracted_lines"),
        ("corrected_by", "users"),
    ):
        op.create_foreign_key(
            op.f(f"fk_field_corrections_org_id_{column}_{target}"),
            "field_corrections", target, ["org_id", column], ["org_id", "id"],
        )  # fmt: skip
    op.create_unique_constraint(
        "uq_field_corrections_one_per_version", "field_corrections",
        ["org_id", "run_id", "extracted_line_id", "name", "document_version"],
        postgresql_nulls_not_distinct=True,
    )  # fmt: skip
    op.create_index(
        op.f("ix_field_corrections_org_id_document_id"), "field_corrections",
        ["org_id", "document_id"],
    )  # fmt: skip
    # Add and read only: a correction is never changed or deleted.
    op.execute("GRANT SELECT, INSERT ON field_corrections TO mizan_app")


def downgrade() -> None:
    op.drop_table("field_corrections")
    op.drop_column("documents", "version")
