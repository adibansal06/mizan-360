"""A Finance Manager says that a page of a scan is blank. The page itself is never changed.

Revision ID: 0014
Revises: 0013
"""

import sqlalchemy as sa
from alembic import op

from mizan.migrations.isolation import isolate

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_table(
        "blank_pages",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("page_no", sa.Integer(), nullable=False),
        sa.Column("marked_by", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_blank_pages")),
    )
    isolate("blank_pages")
    op.create_foreign_key(
        op.f("fk_blank_pages_page"), "blank_pages", "document_pages",
        ["org_id", "document_id", "page_no"], ["org_id", "document_id", "page_no"],
    )  # fmt: skip
    op.create_foreign_key(
        op.f("fk_blank_pages_org_id_marked_by_users"), "blank_pages", "users",
        ["org_id", "marked_by"], ["org_id", "id"],
    )  # fmt: skip
    op.create_unique_constraint(
        op.f("uq_blank_pages_org_id_document_id_page_no"), "blank_pages",
        ["org_id", "document_id", "page_no"],
    )  # fmt: skip
    op.execute("GRANT SELECT, INSERT ON blank_pages TO mizan_app")


def downgrade() -> None:
    op.drop_table("blank_pages")
