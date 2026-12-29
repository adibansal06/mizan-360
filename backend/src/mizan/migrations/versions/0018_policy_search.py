"""The sections of the policy documents, their embeddings, and the calls that made them.

Revision ID: 0018
Revises: 0017
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from mizan.migrations.isolation import isolate

revision: str = "0018"
down_revision: str | None = "0017"
branch_labels: str | None = None
depends_on: str | None = None


def _created_at() -> sa.Column[object]:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
    )


def _id() -> sa.Column[object]:
    return sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False)


def _link(table: str, column: str, target: str) -> None:
    op.create_foreign_key(
        op.f(f"fk_{table}_org_id_{column}_{target}"), table, target,
        ["org_id", column], ["org_id", "id"],
    )  # fmt: skip


def upgrade() -> None:
    op.create_table(
        "text_chunks",
        _id(),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("chunker_version", sa.Text(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("page_no", sa.Integer(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("heading", sa.Text(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("document_version", sa.Integer(), nullable=False),
        sa.Column("valid_from", sa.Date(), nullable=False),
        sa.Column("valid_to", sa.Date(), nullable=True),
        sa.Column("vendor_id", sa.Uuid(), nullable=True),
        sa.Column(
            "words",
            postgresql.TSVECTOR(),
            sa.Computed(
                "setweight(to_tsvector('english'::regconfig, heading), 'A')"
                " || setweight(to_tsvector('english'::regconfig, text), 'D')",
                persisted=True,
            ),
            nullable=False,
        ),
        _created_at(),
        sa.CheckConstraint("page_no >= 1", name=op.f("ck_text_chunks_page_no")),
        sa.CheckConstraint("valid_to >= valid_from", name=op.f("ck_text_chunks_valid")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_text_chunks")),
    )
    isolate("text_chunks")
    _link("text_chunks", "document_id", "documents")
    _link("text_chunks", "vendor_id", "vendors")
    op.create_unique_constraint(
        op.f("uq_text_chunks_org_id_document_id_chunker_version_position"), "text_chunks",
        ["org_id", "document_id", "chunker_version", "position"],
    )  # fmt: skip

    op.create_table(
        "chunk_embeddings",
        _id(),
        sa.Column("chunk_id", sa.Uuid(), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("dimensions", sa.Integer(), nullable=False),
        sa.Column("text_format", sa.Text(), nullable=False),
        sa.Column("text_hash", sa.Text(), nullable=False),
        _created_at(),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_chunk_embeddings")),
    )
    op.execute("ALTER TABLE chunk_embeddings ADD COLUMN embedding vector(1024) NOT NULL")
    op.create_check_constraint(
        op.f("ck_chunk_embeddings_dimensions"), "chunk_embeddings",
        "dimensions = vector_dims(embedding)",
    )  # fmt: skip
    isolate("chunk_embeddings")
    _link("chunk_embeddings", "chunk_id", "text_chunks")
    op.create_unique_constraint(
        op.f("uq_chunk_embeddings_org_id_chunk_id_model_dimensions_text_format"),
        "chunk_embeddings", ["org_id", "chunk_id", "model", "dimensions", "text_format"],
    )  # fmt: skip

    op.create_table(
        "embedding_calls",
        _id(),
        sa.Column("document_id", sa.Uuid(), nullable=True),
        sa.Column("purpose", sa.Text(), nullable=False),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("text_format", sa.Text(), nullable=False),
        sa.Column("texts", sa.Integer(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("cost_usd", sa.Numeric(), nullable=False),
        sa.Column("is_worst_case", sa.Boolean(), nullable=False),
        sa.Column("price_version", sa.Text(), nullable=False),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("request_id", sa.Text(), nullable=True),
        _created_at(),
        sa.CheckConstraint(
            "purpose IN ('document', 'question')", name=op.f("ck_embedding_calls_purpose")
        ),
        sa.CheckConstraint("cost_usd >= 0", name=op.f("ck_embedding_calls_cost_usd")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_embedding_calls")),
    )
    isolate("embedding_calls")
    _link("embedding_calls", "document_id", "documents")
    op.create_index(
        op.f("ix_embedding_calls_org_id_created_at"), "embedding_calls", ["org_id", "created_at"]
    )

    # A section and its embedding are never changed. A new version is a new row.
    op.execute("GRANT SELECT, INSERT ON text_chunks, chunk_embeddings TO mizan_app")
    op.execute("GRANT SELECT, INSERT, UPDATE ON embedding_calls TO mizan_app")


def downgrade() -> None:
    op.drop_table("embedding_calls")
    op.drop_table("chunk_embeddings")
    op.drop_table("text_chunks")
