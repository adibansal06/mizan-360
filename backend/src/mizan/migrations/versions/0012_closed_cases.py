"""A case can close by itself once its invoice matches.

Revision ID: 0012
Revises: 0011
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.add_column("cases", sa.Column("closed_because", JSONB(), nullable=True))
    op.drop_constraint(op.f("ck_cases_status"), "cases")
    op.create_check_constraint(
        op.f("ck_cases_status"), "cases", "status IN ('open', 'closed', 'decided')"
    )
    op.create_check_constraint(
        op.f("ck_cases_closed_because"),
        "cases",
        "(status = 'closed') = (closed_because IS NOT NULL)",
    )
    # Old results are checked again by the new worker when it starts (runs.check_old_results).


def downgrade() -> None:
    op.drop_constraint(op.f("ck_cases_closed_because"), "cases")
    op.drop_column("cases", "closed_because")
    op.execute("UPDATE cases SET status = 'open' WHERE status = 'closed'")
    op.drop_constraint(op.f("ck_cases_status"), "cases")
    op.create_check_constraint(op.f("ck_cases_status"), "cases", "status IN ('open', 'decided')")
