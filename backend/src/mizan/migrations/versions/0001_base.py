"""Extensions, the app role's basic rights, and error_events.

Revision ID: 0001
Revises:
"""

import sqlalchemy as sa
from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")

    op.create_table(
        "error_events",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "occurred_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("category", sa.Text(), nullable=False),
        sa.Column("error_type", sa.Text(), nullable=False),
        sa.Column("location", sa.Text()),
        sa.Column("route", sa.Text()),
        sa.Column("request_id", sa.Text()),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_error_events")),
        sa.CheckConstraint("source IN ('api', 'worker')", name=op.f("ck_error_events_source")),
        sa.CheckConstraint(
            "category IN ('unhandled', 'database')", name=op.f("ck_error_events_category")
        ),
    )
    op.create_index(op.f("ix_error_events_occurred_at"), "error_events", ["occurred_at"])

    # The app role must already exist (docker/postgres/init); this fails loudly if it doesn't.
    op.execute("GRANT USAGE ON SCHEMA public TO mizan_app")
    op.execute("GRANT SELECT ON alembic_version TO mizan_app")
    op.execute("GRANT SELECT, INSERT ON error_events TO mizan_app")


def downgrade() -> None:
    op.drop_table("error_events")
    op.execute("REVOKE SELECT ON alembic_version FROM mizan_app")
    op.execute("REVOKE USAGE ON SCHEMA public FROM mizan_app")
    # Extensions stay: other objects may use them, and they are harmless.
