"""Uploaded documents: details, original files and pages.

Revision ID: 0005
Revises: 0004
"""

import sqlalchemy as sa
from alembic import op

from mizan.migrations.isolation import isolate

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | None = None
depends_on: str | None = None


def _id() -> sa.Column[object]:
    return sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False)


def _now(name: str) -> sa.Column[object]:
    return sa.Column(name, sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def upgrade() -> None:
    op.create_table(
        "documents",
        _id(),
        sa.Column("doc_type", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), server_default="uploaded", nullable=False),
        sa.Column("failure_reason", sa.Text()),
        sa.Column("sha256", sa.Text(), nullable=False),
        sa.Column("file_name", sa.Text(), nullable=False),
        sa.Column("byte_size", sa.Integer(), nullable=False),
        sa.Column("page_count", sa.Integer(), nullable=False),
        sa.Column("document_number", sa.Text()),
        sa.Column("vendor_name", sa.Text()),
        _now("created_at"),
        _now("updated_at"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_documents")),
        sa.CheckConstraint(
            "doc_type IN ('invoice', 'purchase_order', 'goods_receipt', 'credit_note', 'policy',"
            " 'other')",
            name=op.f("ck_documents_doc_type"),
        ),
        sa.CheckConstraint(
            "status IN ('uploaded', 'processing', 'extracted', 'needs_review', 'verified',"
            " 'failed')",
            name=op.f("ck_documents_status"),
        ),
        sa.CheckConstraint(
            "(status = 'failed') = (failure_reason IS NOT NULL)",
            name=op.f("ck_documents_failed_has_reason"),
        ),
    )
    isolate("documents")
    op.create_unique_constraint(
        op.f("uq_documents_org_id_sha256"), "documents", ["org_id", "sha256"]
    )
    op.create_index(
        op.f("ix_documents_org_id_created_at_id"), "documents", ["org_id", "created_at", "id"]
    )

    op.create_table(
        "document_blobs",
        _id(),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("content", sa.LargeBinary(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_document_blobs")),
    )
    op.create_table(
        "document_pages",
        _id(),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("page_no", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("image", sa.LargeBinary(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_document_pages")),
        sa.CheckConstraint("page_no >= 1", name=op.f("ck_document_pages_page_no")),
    )
    for table, key in (
        ("document_blobs", ["org_id", "document_id"]),
        ("document_pages", ["org_id", "document_id", "page_no"]),
    ):
        isolate(table)
        op.create_unique_constraint(op.f(f"uq_{table}_{'_'.join(key)}"), table, key)
        op.create_foreign_key(
            op.f(f"fk_{table}_org_id_document_id_documents"),
            table,
            "documents",
            ["org_id", "document_id"],
            ["org_id", "id"],
        )

    op.execute("GRANT SELECT, INSERT, UPDATE ON documents TO mizan_app")
    # The original file and what was read from it never change.
    op.execute("GRANT SELECT, INSERT ON document_blobs, document_pages TO mizan_app")


def downgrade() -> None:
    for table in ("document_pages", "document_blobs", "documents"):
        op.drop_table(table)
