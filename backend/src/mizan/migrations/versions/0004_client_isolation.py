"""Client isolation for the Day 1 tables (ADR-023).

Revision ID: 0004
Revises: 0003
"""

import sqlalchemy as sa
from alembic import op

from mizan.migrations.isolation import CURRENT_ORG

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | None = None
depends_on: str | None = None

# Some of their rows are written before the client is known, such as a failed login.
EVENT_TABLES = ("audit_events", "error_events")


def upgrade() -> None:
    op.add_column("jobs", sa.Column("org_id", sa.Uuid()))
    _give_existing_jobs_a_client()
    op.alter_column("jobs", "org_id", nullable=False)
    op.create_foreign_key(op.f("fk_jobs_org_id_orgs"), "jobs", "orgs", ["org_id"], ["id"])
    op.drop_constraint(op.f("uq_jobs_idempotency_key"), "jobs")
    op.create_unique_constraint(
        op.f("uq_jobs_org_id_idempotency_key"), "jobs", ["org_id", "idempotency_key"]
    )

    op.add_column("error_events", sa.Column("org_id", sa.Uuid()))
    op.create_foreign_key(
        op.f("fk_error_events_org_id_orgs"), "error_events", "orgs", ["org_id"], ["id"]
    )

    # An audit row can only name a user of its own client. Postgres skips a two-column link when
    # one column is NULL, so the check stops a row from naming a user without a client.
    op.create_unique_constraint(op.f("uq_users_org_id_id"), "users", ["org_id", "id"])
    op.drop_constraint(op.f("fk_audit_events_actor_user_id_users"), "audit_events")
    op.create_foreign_key(
        op.f("fk_audit_events_org_id_actor_user_id_users"),
        "audit_events",
        "users",
        ["org_id", "actor_user_id"],
        ["org_id", "id"],
    )
    op.create_check_constraint(
        op.f("ck_audit_events_actor_has_org"),
        "audit_events",
        "actor_user_id IS NULL OR org_id IS NOT NULL",
    )

    for table in EVENT_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY read_own_client ON {table} FOR SELECT USING (org_id = {CURRENT_ORG})"
        )
        op.execute(
            f"CREATE POLICY add_own_client_or_before_login ON {table} FOR INSERT"
            f" WITH CHECK ({CURRENT_ORG} IS NULL OR org_id = {CURRENT_ORG})"
        )


def _give_existing_jobs_a_client() -> None:
    conn = op.get_bind()
    job_count = conn.scalar(sa.text("SELECT count(*) FROM jobs"))
    if not job_count:
        return
    orgs = conn.scalars(sa.text("SELECT id FROM orgs")).all()
    if len(orgs) != 1:
        raise RuntimeError(
            f"Migration 0004 can't tell which client the {job_count} existing jobs belong to:"
            f" it needs exactly 1 row in orgs and found {len(orgs)}. Nothing was changed."
            " Delete the old jobs, or finish them before adding a second client, then try again."
        )
    conn.execute(sa.text("UPDATE jobs SET org_id = :org_id"), {"org_id": orgs[0]})


def downgrade() -> None:
    for table in EVENT_TABLES:
        op.execute(f"DROP POLICY add_own_client_or_before_login ON {table}")
        op.execute(f"DROP POLICY read_own_client ON {table}")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
    op.drop_constraint(op.f("ck_audit_events_actor_has_org"), "audit_events")
    op.drop_constraint(op.f("fk_audit_events_org_id_actor_user_id_users"), "audit_events")
    op.create_foreign_key(
        op.f("fk_audit_events_actor_user_id_users"),
        "audit_events",
        "users",
        ["actor_user_id"],
        ["id"],
    )
    op.drop_constraint(op.f("uq_users_org_id_id"), "users")
    op.drop_column("error_events", "org_id")
    # Fails if two clients have used the same key, because the old rule allowed it only once.
    op.drop_constraint(op.f("uq_jobs_org_id_idempotency_key"), "jobs")
    op.create_unique_constraint(op.f("uq_jobs_idempotency_key"), "jobs", ["idempotency_key"])
    op.drop_column("jobs", "org_id")
