"""Whether a page's text comes from the file itself or from OCR.

Revision ID: 0011
Revises: 0010
"""

import sqlalchemy as sa
from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    # Every page saved so far has its text from the file. No default afterwards: text from OCR must
    # never pass as the file's own by accident.
    op.add_column(
        "document_pages",
        sa.Column("text_source", sa.Text(), server_default="file", nullable=False),
    )
    op.alter_column("document_pages", "text_source", server_default=None)
    op.create_check_constraint(
        op.f("ck_document_pages_text_source"), "document_pages", "text_source IN ('file', 'ocr')"
    )


def downgrade() -> None:
    op.drop_column("document_pages", "text_source")
