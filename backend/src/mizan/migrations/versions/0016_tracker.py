"""The chosen tracker, and which row belongs to which case.

Revision ID: 0016
Revises: 0015
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from mizan.migrations.isolation import isolate

revision: str = "0016"
down_revision: str | None = "0015"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_table(
        "tracker_connections",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("spreadsheet_id", sa.Text(), nullable=False),
        sa.Column("spreadsheet_name", sa.Text(), nullable=False),
        sa.Column("sheet_id", sa.BigInteger(), nullable=False),
        sa.Column("sheet_title", sa.Text(), nullable=False),
        sa.Column("column_map", postgresql.JSONB(), nullable=False),
        sa.Column("header_fingerprint", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), server_default="ready", nullable=False),
        sa.Column("prepared_by", sa.Uuid(), nullable=False),
        sa.Column(
            "prepared_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("replaced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "status IN ('ready', 'paused')", name=op.f("ck_tracker_connections_status")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tracker_connections")),
    )
    isolate("tracker_connections")
    op.create_foreign_key(
        op.f("fk_tracker_connections_org_id_prepared_by_users"), "tracker_connections", "users",
        ["org_id", "prepared_by"], ["org_id", "id"],
    )  # fmt: skip
    op.create_index(
        "uq_tracker_connections_one_in_use", "tracker_connections", ["org_id"], unique=True,
        postgresql_where=sa.text("replaced_at IS NULL"),
    )  # fmt: skip
    op.execute("GRANT SELECT, INSERT, UPDATE ON tracker_connections TO mizan_app")

    op.create_table(
        "tracker_rows",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("connection_id", sa.Uuid(), nullable=False),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("last_seen_values", postgresql.JSONB(), nullable=False),
        sa.Column(
            "last_written_values", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("created_by_mizan", sa.Boolean(), nullable=False),
        sa.Column(
            "linked_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tracker_rows")),
    )  # fmt: skip
    isolate("tracker_rows")
    for column, table in (("connection_id", "tracker_connections"), ("case_id", "cases")):
        op.create_foreign_key(
            op.f(f"fk_tracker_rows_org_id_{column}_{table}"), "tracker_rows", table,
            ["org_id", column], ["org_id", "id"],
        )  # fmt: skip
    op.create_unique_constraint(
        op.f("uq_tracker_rows_org_id_connection_id_case_id"), "tracker_rows",
        ["org_id", "connection_id", "case_id"],
    )  # fmt: skip
    op.execute("GRANT SELECT, INSERT, UPDATE ON tracker_rows TO mizan_app")


def downgrade() -> None:
    op.drop_table("tracker_rows")
    op.drop_table("tracker_connections")
