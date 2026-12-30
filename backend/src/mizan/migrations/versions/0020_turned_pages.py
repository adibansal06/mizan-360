"""How far Mizan turned a scanned page to read it.

Revision ID: 0020
Revises: 0019
"""

import sqlalchemy as sa
from alembic import op

revision: str = "0020"
down_revision: str | None = "0019"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.add_column(
        "document_pages", sa.Column("turned", sa.Integer(), server_default="0", nullable=False)
    )
    op.create_check_constraint(
        op.f("ck_document_pages_turned"), "document_pages", "turned IN (0, 90, 180, 270)"
    )
    # Scans that were refused may only have been turned. Uploading the same file again finds the
    # refused document, so the worker reads its file again. The AI is asked only if a page is clear.
    op.execute("""
        DELETE FROM document_pages p USING documents d
        WHERE d.id = p.document_id AND d.failure_reason = 'unreadable_scan'
    """)
    op.execute("""
        UPDATE jobs SET status = 'queued', max_attempts = attempts + 5, run_after = now(),
            last_error = NULL
        FROM documents d
        WHERE jobs.type = 'ingest' AND jobs.status = 'failed'
            AND jobs.payload->>'document_id' = d.id::text AND d.failure_reason = 'unreadable_scan'
    """)
    op.execute("""
        UPDATE documents SET status = 'uploaded', failure_reason = NULL
        WHERE failure_reason = 'unreadable_scan'
    """)


def downgrade() -> None:
    op.drop_column("document_pages", "turned")
