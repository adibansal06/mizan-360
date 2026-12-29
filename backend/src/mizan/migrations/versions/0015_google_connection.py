"""The connection to Google, and a record of every call.

Revision ID: 0015
Revises: 0014
"""

import sqlalchemy as sa
from alembic import op

from mizan.migrations.isolation import isolate

revision: str = "0015"
down_revision: str | None = "0014"
branch_labels: str | None = None
depends_on: str | None = None


def _id() -> sa.Column[object]:
    return sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False)


def _now(name: str) -> sa.Column[object]:
    return sa.Column(name, sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def _link_to_user(table: str, column: str) -> None:
    op.create_foreign_key(
        op.f(f"fk_{table}_org_id_{column}_users"), table, "users",
        ["org_id", column], ["org_id", "id"],
    )  # fmt: skip


def upgrade() -> None:
    op.create_table(
        "oauth_credentials",
        _id(),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("account_id", sa.Text(), nullable=False),
        sa.Column("account_email", sa.Text(), nullable=False),
        sa.Column("refresh_token_encrypted", sa.LargeBinary(), nullable=True),
        sa.Column("connected_by", sa.Uuid(), nullable=False),
        _now("connected_at"),
        _now("updated_at"),
        sa.CheckConstraint(
            "status IN ('connected', 'needs_reconnect', 'disconnected')",
            name=op.f("ck_oauth_credentials_status"),
        ),
        sa.CheckConstraint(
            "(status = 'disconnected') = (refresh_token_encrypted IS NULL)",
            name=op.f("ck_oauth_credentials_token"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_oauth_credentials")),
    )
    isolate("oauth_credentials")
    op.create_unique_constraint(
        op.f("uq_oauth_credentials_org_id"), "oauth_credentials", ["org_id"]
    )
    _link_to_user("oauth_credentials", "connected_by")
    op.execute("GRANT SELECT, INSERT, UPDATE ON oauth_credentials TO mizan_app")

    op.create_table(
        "oauth_states",
        _id(),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("state_hash", sa.Text(), nullable=False),
        sa.Column("session_hash", sa.Text(), nullable=False),
        sa.Column("verifier_encrypted", sa.LargeBinary(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_oauth_states")),
    )
    isolate("oauth_states")
    op.create_unique_constraint(
        op.f("uq_oauth_states_org_id_state_hash"), "oauth_states", ["org_id", "state_hash"]
    )
    _link_to_user("oauth_states", "user_id")
    op.execute("GRANT SELECT, INSERT, DELETE ON oauth_states TO mizan_app")

    op.create_table(
        "integration_calls",
        _id(),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("operation", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("latency_ms", sa.Integer(), nullable=False),
        sa.Column("request_id", sa.Text(), nullable=True),
        _now("created_at"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_integration_calls")),
    )
    isolate("integration_calls")
    op.create_index(
        op.f("ix_integration_calls_org_id_created_at"), "integration_calls",
        ["org_id", "created_at"],
    )  # fmt: skip
    op.execute("GRANT SELECT, INSERT ON integration_calls TO mizan_app")


def downgrade() -> None:
    for table in ("integration_calls", "oauth_states", "oauth_credentials"):
        op.drop_table(table)
