"""Each page's words with their positions, in the order of the file.

Revision ID: 0006
Revises: 0005
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    # A saved page has no words, and the app can't change it. So remove it and have the worker read
    # the file again. A failed document waits for Retry, as before.
    op.execute("DELETE FROM document_pages")
    op.execute("""
        UPDATE jobs SET status = 'queued', max_attempts = attempts + 5, run_after = now()
        WHERE type = 'ingest' AND status = 'done'
    """)
    op.execute("""
        UPDATE documents SET status = 'uploaded' WHERE status = 'processing'
    """)
    op.add_column("document_pages", sa.Column("words", JSONB(), nullable=False))


def downgrade() -> None:
    op.drop_column("document_pages", "words")
