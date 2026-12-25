"""Client isolation for new tables (docs/DATA_MODEL.md, "Client isolation").

Applied migrations use this file, so don't change what it does. Write a new function instead.
"""

import sqlalchemy as sa
from alembic import op

# On a reused connection an unset value is '', not NULL. Without NULLIF the cast would fail.
CURRENT_ORG = "NULLIF(current_setting('app.org_id', true), '')::uuid"


def isolate(table: str) -> None:
    """Lock a new, empty table to the current client. Call it right after op.create_table().

    Links to other client-owned tables must include org_id: (org_id, x_id) -> x (org_id, id).
    """
    op.add_column(
        table, sa.Column("org_id", sa.Uuid(), server_default=sa.text(CURRENT_ORG), nullable=False)
    )
    op.create_foreign_key(f"fk_{table}_org_id_orgs", table, "orgs", ["org_id"], ["id"])
    op.create_unique_constraint(f"uq_{table}_org_id_id", table, ["org_id", "id"])
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY client_isolation ON {table}"
        f" USING (org_id = {CURRENT_ORG}) WITH CHECK (org_id = {CURRENT_ORG})"
    )
