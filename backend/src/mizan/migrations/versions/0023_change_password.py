"""The app may change a person's password hash, and nothing else about a user.

Revision ID: 0023
Revises: 0022
"""

from alembic import op

revision: str = "0023"
down_revision: str | None = "0022"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.execute("GRANT UPDATE (password_hash) ON users TO mizan_app")


def downgrade() -> None:
    op.execute("REVOKE UPDATE (password_hash) ON users FROM mizan_app")
