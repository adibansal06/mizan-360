"""Vendors, and which vendor each document belongs to.

Revision ID: 0009
Revises: 0008
"""

import sqlalchemy as sa
from alembic import op

from mizan.migrations.isolation import isolate

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | None = None
depends_on: str | None = None

_TIME = sa.DateTime(timezone=True)


def _table(name: str, *columns: sa.Column[object], checks: dict[str, str] | None = None) -> None:
    op.create_table(
        name,
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        *columns,
        sa.Column("created_at", _TIME, server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{name}")),
        *(
            sa.CheckConstraint(rule, name=op.f(f"ck_{name}_{label}"))
            for label, rule in (checks or {}).items()
        ),
    )
    isolate(name)


def _link(table: str, column: str, target: str) -> None:
    op.create_foreign_key(
        op.f(f"fk_{table}_org_id_{column}_{target}"),
        table, target, ["org_id", column], ["org_id", "id"],
    )  # fmt: skip


def upgrade() -> None:
    _table(
        "vendors",
        sa.Column("name", sa.Text()),
        sa.Column("status", sa.Text(), server_default="unverified", nullable=False),
        sa.Column("confirmed_by", sa.Uuid()),
        sa.Column("confirmed_at", _TIME),
        sa.Column("confirm_reason", sa.Text()),
        checks={
            "status": "status IN ('unverified', 'confirmed')",
            "confirmed_by_a_person": "num_nonnulls(confirmed_by, confirmed_at) ="
            " CASE status WHEN 'confirmed' THEN 2 ELSE 0 END",
        },
    )
    _link("vendors", "confirmed_by", "users")

    _table(
        "vendor_identifiers",
        sa.Column("vendor_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("value", sa.Text(), nullable=False),
        checks={"kind": "kind IN ('gstin', 'pan')"},
    )
    _link("vendor_identifiers", "vendor_id", "vendors")
    op.create_unique_constraint(
        op.f("uq_vendor_identifiers_org_id_kind_value"), "vendor_identifiers",
        ["org_id", "kind", "value"],
    )  # fmt: skip
    op.create_index(
        op.f("ix_vendor_identifiers_org_id_vendor_id"), "vendor_identifiers",
        ["org_id", "vendor_id"],
    )  # fmt: skip

    _table(
        "vendor_aliases",
        sa.Column("vendor_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("name_key", sa.Text(), nullable=False),
    )
    _link("vendor_aliases", "vendor_id", "vendors")
    op.create_unique_constraint(
        op.f("uq_vendor_aliases_org_id_vendor_id_name_key"), "vendor_aliases",
        ["org_id", "vendor_id", "name_key"],
    )  # fmt: skip

    op.add_column("documents", sa.Column("vendor_id", sa.Uuid()))
    op.add_column("documents", sa.Column("vendor_linked_via", sa.Text()))
    op.add_column("documents", sa.Column("vendor_linked_by", sa.Uuid()))
    op.add_column("documents", sa.Column("vendor_linked_at", _TIME))
    op.add_column("documents", sa.Column("vendor_link_reason", sa.Text()))
    _link("documents", "vendor_id", "vendors")
    _link("documents", "vendor_linked_by", "users")
    for name, rule in {
        "vendor_linked_via": "vendor_linked_via IN ('gstin', 'person')",
        "vendor_link_complete": "num_nonnulls(vendor_id, vendor_linked_via, vendor_linked_at)"
        " IN (0, 3)",
        "vendor_linked_by_a_person": "(vendor_linked_by IS NOT NULL) ="
        " (vendor_linked_via IS NOT DISTINCT FROM 'person')",
    }.items():
        op.create_check_constraint(op.f(f"ck_documents_{name}"), "documents", rule)
    op.create_index(op.f("ix_documents_org_id_vendor_id"), "documents", ["org_id", "vendor_id"])

    op.execute("GRANT SELECT, INSERT, UPDATE ON vendors TO mizan_app")
    # An identifier or a name is never changed or moved to another vendor.
    op.execute("GRANT SELECT, INSERT ON vendor_identifiers, vendor_aliases TO mizan_app")

    # Documents that were read before there were vendors: the worker links them and checks again.
    op.execute("""
        INSERT INTO jobs (org_id, type, payload, idempotency_key)
        SELECT org_id, 'reconcile', jsonb_build_object('document_id', document_id),
               'reconcile:' || document_id || '\\:vendors'
        FROM (SELECT org_id, document_id FROM purchase_orders
              UNION ALL SELECT org_id, document_id FROM goods_receipts
              UNION ALL SELECT org_id, document_id FROM invoices) AS records
    """)


def downgrade() -> None:
    op.execute("DELETE FROM jobs WHERE idempotency_key LIKE 'reconcile:%\\:vendors'")
    for column in (
        "vendor_link_reason", "vendor_linked_at", "vendor_linked_by", "vendor_linked_via",
        "vendor_id",
    ):  # fmt: skip
        op.drop_column("documents", column)
    for table in ("vendor_aliases", "vendor_identifiers", "vendors"):
        op.drop_table(table)
