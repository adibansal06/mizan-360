"""Questions to Ask Mizan, and the calls to the AI for each.

Revision ID: 0024
Revises: 0023
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from mizan.migrations.isolation import isolate

revision: str = "0024"
down_revision: str | None = "0023"
branch_labels: str | None = None
depends_on: str | None = None


def _time(name: str, *, now: bool = False) -> sa.Column[object]:
    default = sa.func.now() if now else None
    return sa.Column(name, sa.DateTime(timezone=True), server_default=default, nullable=not now)


def upgrade() -> None:
    op.create_table(
        "ask_questions",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        sa.Column("asked_by", sa.Uuid(), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("attempt", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column(
            "steps", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False
        ),
        sa.Column("answer", postgresql.JSONB(none_as_null=True), nullable=True),
        sa.Column("checked", postgresql.JSONB(none_as_null=True), nullable=True),
        sa.Column("model", sa.Text(), nullable=True),
        sa.Column("prompt_version", sa.Text(), nullable=True),
        _time("created_at", now=True),
        _time("asked_at", now=True),
        _time("started_at"),
        _time("finished_at"),
        sa.CheckConstraint(
            "state IN ('waiting', 'answered', 'asked_back', 'cannot', 'unusable', 'failed')",
            name=op.f("ck_ask_questions_state"),
        ),
        sa.CheckConstraint(
            "(state = 'failed') = (error IS NOT NULL)", name=op.f("ck_ask_questions_error")
        ),
        sa.CheckConstraint(
            "(state = 'waiting') = (finished_at IS NULL)",
            name=op.f("ck_ask_questions_finished_at"),
        ),
        sa.CheckConstraint(
            "state NOT IN ('answered', 'asked_back', 'cannot') OR (answer IS NOT NULL"
            " AND checked IS NOT NULL AND model IS NOT NULL AND prompt_version IS NOT NULL)",
            name=op.f("ck_ask_questions_answer"),
        ),
        sa.CheckConstraint(
            "char_length(question) BETWEEN 1 AND 1000", name=op.f("ck_ask_questions_question")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ask_questions")),
    )
    isolate("ask_questions")
    op.create_foreign_key(
        op.f("fk_ask_questions_org_id_asked_by_users"), "ask_questions", "users",
        ["org_id", "asked_by"], ["org_id", "id"],
    )  # fmt: skip
    op.create_index(
        op.f("ix_ask_questions_org_id_conversation_id_created_at"),
        "ask_questions",
        ["org_id", "conversation_id", "created_at"],
    )
    op.create_index(
        "uq_ask_questions_waiting", "ask_questions", ["org_id", "conversation_id"],
        unique=True, postgresql_where=sa.text("state = 'waiting'"),
    )  # fmt: skip
    op.execute("GRANT SELECT, INSERT, UPDATE ON ask_questions TO mizan_app")

    op.add_column("llm_calls", sa.Column("question_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_llm_calls_org_id_question_id_ask_questions"), "llm_calls", "ask_questions",
        ["org_id", "question_id"], ["org_id", "id"],
    )  # fmt: skip
    op.create_index(op.f("ix_llm_calls_org_id_question_id"), "llm_calls", ["org_id", "question_id"])


def downgrade() -> None:
    op.drop_column("llm_calls", "question_id")
    op.drop_table("ask_questions")
