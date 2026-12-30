"""Email addresses of vendors, and emails to them.

Revision ID: 0021
Revises: 0020
"""

from datetime import datetime
from uuid import UUID

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from mizan.migrations.isolation import isolate

revision: str = "0021"
down_revision: str | None = "0020"
branch_labels: str | None = None
depends_on: str | None = None

_LINKS = {
    "vendor_contacts": {"vendor_id": "vendors", "added_by": "users", "removed_by": "users"},
    "email_messages": {
        "invoice_id": "invoices", "run_id": "reconciliation_runs",
        "contact_id": "vendor_contacts", "created_by": "users", "confirmed_by": "users",
        "sent_by": "users", "settled_by": "users",
    },
}  # fmt: skip


def _when(name: str, *, now: bool = False) -> sa.Column[datetime]:
    default = sa.func.now() if now else None
    return sa.Column(name, sa.DateTime(timezone=True), server_default=default, nullable=not now)


def _id() -> sa.Column[UUID]:
    return sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False)


def upgrade() -> None:
    op.create_table(
        "vendor_contacts",
        _id(),
        sa.Column("vendor_id", sa.Uuid(), nullable=False),
        sa.Column("email", sa.Text(), nullable=False),
        sa.Column("added_by", sa.Uuid(), nullable=False),
        _when("added_at", now=True),
        sa.Column("removed_by", sa.Uuid(), nullable=True),
        _when("removed_at"),
        sa.CheckConstraint(
            r"email ~ '^[^\s@,;<>]+@[^\s@,;<>]+$' AND email = lower(email)",
            name=op.f("ck_vendor_contacts_email"),
        ),
        sa.CheckConstraint(
            "(removed_by IS NULL) = (removed_at IS NULL)", name=op.f("ck_vendor_contacts_removed")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_vendor_contacts")),
    )
    op.create_table(
        "email_messages",
        _id(),
        sa.Column("invoice_id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("contact_id", sa.Uuid(), nullable=True),
        sa.Column("reference", sa.Text(), nullable=False),
        sa.Column("request", sa.Text(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("about", postgresql.JSONB(), nullable=False),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("text", sa.Text(), nullable=True),
        sa.Column("written_by", sa.Text(), nullable=True),
        sa.Column("template_because", sa.Text(), nullable=True),
        sa.Column("model", sa.Text(), nullable=True),
        sa.Column("prompt_version", sa.Text(), nullable=True),
        sa.Column("recipient", sa.Text(), nullable=True),
        sa.Column("body", sa.Text(), nullable=True),
        sa.Column("sha256", sa.Text(), nullable=True),
        sa.Column("provider_message_id", sa.Text(), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        _when("created_at", now=True),
        sa.Column("confirmed_by", sa.Uuid(), nullable=True),
        _when("confirmed_at"),
        sa.Column("sent_by", sa.Uuid(), nullable=True),
        _when("sending_at"),
        _when("sent_at"),
        sa.Column("settled_by", sa.Uuid(), nullable=True),
        _when("settled_at"),
        sa.CheckConstraint(
            "state IN ('writing', 'draft', 'confirmed', 'queued', 'sending', 'sent', 'failed',"
            " 'unknown')",
            name=op.f("ck_email_messages_state"),
        ),
        sa.CheckConstraint(
            "request IN ('explain', 'corrected_invoice', 'credit_note')",
            name=op.f("ck_email_messages_request"),
        ),
        sa.CheckConstraint(
            "CASE WHEN state IN ('writing', 'draft') THEN num_nonnulls(recipient, body, sha256,"
            " confirmed_by, confirmed_at) = 0 ELSE num_nonnulls(contact_id, recipient, body,"
            " sha256, confirmed_by, confirmed_at) = 6 END",
            name=op.f("ck_email_messages_confirmed"),
        ),
        sa.CheckConstraint(
            "state NOT IN ('sending', 'sent', 'unknown') OR num_nonnulls(sent_by, sending_at) = 2",
            name=op.f("ck_email_messages_sending"),
        ),
        sa.CheckConstraint(
            "(state = 'sent') = (sent_at IS NOT NULL)", name=op.f("ck_email_messages_sent")
        ),
        sa.CheckConstraint(
            "(state = 'writing') = (text IS NULL)", name=op.f("ck_email_messages_text")
        ),
        sa.CheckConstraint(
            r"subject !~ '[\r\n]' AND recipient !~ '[\s,;<>]'",
            name=op.f("ck_email_messages_one_line"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_email_messages")),
    )  # fmt: skip
    for table, links in _LINKS.items():
        isolate(table)
        for column, target in links.items():
            op.create_foreign_key(
                op.f(f"fk_{table}_org_id_{column}_{target}"), table, target,
                ["org_id", column], ["org_id", "id"],
            )  # fmt: skip
        op.execute(f"GRANT SELECT, INSERT, UPDATE ON {table} TO mizan_app")
    op.create_index(
        "uq_vendor_contacts_in_use", "vendor_contacts", ["org_id", "vendor_id", "email"],
        unique=True, postgresql_where=sa.text("removed_at IS NULL"),
    )  # fmt: skip
    op.create_unique_constraint(
        op.f("uq_email_messages_org_id_reference"), "email_messages", ["org_id", "reference"]
    )
    op.create_index(
        op.f("ix_email_messages_org_id_invoice_id"), "email_messages", ["org_id", "invoice_id"]
    )
    # For each result one email at a time. Another one can only follow one that was sent.
    op.create_index(
        "uq_email_messages_one_open", "email_messages", ["org_id", "run_id"], unique=True,
        postgresql_where=sa.text("state <> 'sent'"),
    )  # fmt: skip


def downgrade() -> None:
    op.drop_table("email_messages")
    op.drop_table("vendor_contacts")
