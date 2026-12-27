"""What the AI read, what it cost, and the orders, receipts and invoices made from it.

Revision ID: 0007
Revises: 0006
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

from mizan.migrations.isolation import isolate

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | None = None
depends_on: str | None = None

Column = sa.Column[object]


def _id() -> Column:
    return sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False)


def _now() -> Column:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
    )


def _needs(name: str, kind: object) -> Column:
    return sa.Column(name, kind, nullable=False)  # type: ignore[arg-type]


def _texts(*names: str) -> list[Column]:
    return [sa.Column(name, sa.Text()) for name in names]


def _numbers(*names: str) -> list[Column]:
    return [sa.Column(name, sa.Numeric()) for name in names]


def _dates(*names: str) -> list[Column]:
    return [sa.Column(name, sa.Date()) for name in names]


def _table(
    name: str,
    *columns: Column,
    links: dict[str, str],
    unique: tuple[str, ...] = (),
    checks: dict[str, str] | None = None,
) -> None:
    """A client-owned table. `links`: column -> table, always including the client."""
    op.create_table(
        name,
        _id(),
        *columns,
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{name}")),
        *(
            sa.CheckConstraint(rule, name=op.f(f"ck_{name}_{label}"))
            for label, rule in (checks or {}).items()
        ),
    )
    isolate(name)
    for column, target in links.items():
        op.create_foreign_key(
            op.f(f"fk_{name}_org_id_{column}_{target}"),
            name, target, ["org_id", column], ["org_id", "id"],
        )  # fmt: skip
    if unique:
        key = ["org_id", *unique]
        op.create_unique_constraint(op.f(f"uq_{name}_{'_'.join(key)}"), name, key)


_PARTIES = ("vendor_name", "vendor_gstin", "buyer_name", "buyer_gstin")
_TOTALS = ("subtotal", "discount", "tax_total", "grand_total")


def _record(name: str, *columns: Column) -> None:
    """One per document. Its number isn't unique: if two orders share one, a person decides."""
    _table(
        name,
        _needs("document_id", sa.Uuid()),
        _needs("run_id", sa.Uuid()),
        *_texts("document_number"),
        *_dates("document_date"),
        *columns,
        _now(),
        links={"document_id": "documents", "run_id": "extraction_runs"},
        unique=("document_id",),
    )


def _lines(name: str, parent: str, table: str, *columns: Column, **options: object) -> None:
    _table(
        name,
        _needs(parent, sa.Uuid()),
        _needs("extracted_line_id", sa.Uuid()),
        _needs("position", sa.Integer()),
        *_texts("line_no", "item_code", "description", "unit"),
        *columns,
        links={parent: table, "extracted_line_id": "extracted_lines"},
        unique=("extracted_line_id",),
        **options,  # type: ignore[arg-type]
    )
    op.create_index(op.f(f"ix_{name}_org_id_{parent}"), name, ["org_id", parent])


def upgrade() -> None:
    op.add_column("documents", sa.Column("detected_type", sa.Text()))
    op.add_column("documents", sa.Column("type_chosen_by", sa.Uuid()))
    op.add_column("documents", sa.Column("type_chosen_at", sa.DateTime(timezone=True)))
    op.create_check_constraint(
        op.f("ck_documents_detected_type"),
        "documents",
        "detected_type IN ('invoice', 'purchase_order', 'goods_receipt', 'credit_note', 'other')",
    )
    op.create_check_constraint(
        op.f("ck_documents_type_chosen"),
        "documents",
        "(type_chosen_by IS NULL) = (type_chosen_at IS NULL)",
    )
    op.create_foreign_key(
        op.f("fk_documents_org_id_type_chosen_by_users"),
        "documents", "users", ["org_id", "type_chosen_by"], ["org_id", "id"],
    )  # fmt: skip

    _table(
        "llm_calls",
        sa.Column("document_id", sa.Uuid()),
        *(
            _needs(name, sa.Text())
            for name in ("purpose", "provider", "model", "prompt_version", "status")
        ),
        sa.Column("input_tokens", sa.Integer()),
        sa.Column("output_tokens", sa.Integer()),
        _needs("cost_usd", sa.Numeric()),
        _needs("is_worst_case", sa.Boolean()),
        _needs("price_version", sa.Text()),
        sa.Column("latency_ms", sa.Integer()),
        sa.Column("request_id", sa.Text()),
        _now(),
        links={"document_id": "documents"},
        checks={"cost_usd": "cost_usd >= 0"},
    )
    op.create_index(op.f("ix_llm_calls_org_id_created_at"), "llm_calls", ["org_id", "created_at"])
    op.create_index(op.f("ix_llm_calls_org_id_document_id"), "llm_calls", ["org_id", "document_id"])

    _table(
        "extraction_runs",
        _needs("document_id", sa.Uuid()),
        _needs("llm_call_id", sa.Uuid()),
        *(
            _needs(name, sa.Text())
            for name in ("doc_type", "model", "prompt_version", "input_hash", "stop_reason")
        ),
        _needs("answer", sa.Text()),
        sa.Column("problems", JSONB(none_as_null=True)),
        _now(),
        links={"document_id": "documents", "llm_call_id": "llm_calls"},
        unique=("llm_call_id",),
    )
    op.create_index(
        op.f("ix_extraction_runs_org_id_document_id_created_at"),
        "extraction_runs",
        ["org_id", "document_id", "created_at"],
    )
    _table(
        "extracted_fields",
        _needs("run_id", sa.Uuid()),
        _needs("name", sa.Text()),
        *_texts("raw_text", "value"),
        sa.Column("page_no", sa.Integer()),
        *_texts("evidence"),
        _needs("confidence", sa.Text()),
        *_texts("problem"),
        _needs("needs_check", sa.Boolean()),
        links={"run_id": "extraction_runs"},
        unique=("run_id", "name"),
        checks={"confidence": "confidence IN ('verified', 'plausible', 'low', 'missing')"},
    )
    _table(
        "extracted_lines",
        _needs("run_id", sa.Uuid()),
        _needs("kind", sa.Text()),
        _needs("position", sa.Integer()),
        _needs("page_no", sa.Integer()),
        _needs("evidence", sa.Text()),
        _needs("cells", JSONB()),
        links={"run_id": "extraction_runs"},
        unique=("run_id", "kind", "position"),
        checks={"kind": "kind IN ('line', 'charge')"},
    )

    _record("purchase_orders", *_texts(*_PARTIES, "currency"), *_numbers(*_TOTALS))
    _record("goods_receipts", *_texts("vendor_name", "vendor_gstin", "po_reference"))
    _record(
        "invoices",
        *_dates("due_date"),
        *_texts(*_PARTIES, "po_reference", "place_of_supply", "currency"),
        *_numbers(*_TOTALS, "cgst_rate", "cgst", "sgst_rate", "sgst", "igst_rate", "igst"),
        *_numbers("round_off"),
    )
    for table, columns in (
        ("purchase_orders", ["org_id", "document_number"]),
        ("goods_receipts", ["org_id", "po_reference"]),
        ("invoices", ["org_id", "po_reference"]),
    ):
        op.create_index(op.f(f"ix_{table}_{'_'.join(columns)}"), table, columns)
    priced = ("qty", "unit_price", "discount", "tax_rate", "amount")
    _lines(
        "po_lines", "purchase_order_id", "purchase_orders",
        *_texts("hsn_sac"), *_numbers(*priced), sa.Column("receipt_required", sa.Boolean()),
    )  # fmt: skip
    _lines(
        "grn_lines", "goods_receipt_id", "goods_receipts",
        *_numbers("received_qty", "rejected_qty", "accepted_qty"),
    )  # fmt: skip
    _lines(
        "invoice_lines", "invoice_id", "invoices",
        *_texts("hsn_sac"), *_numbers(*priced), _needs("line_kind", sa.Text()),
        checks={
            "line_kind": "line_kind IN ('item', 'freight', 'packing', 'other_charge', 'discount',"
            " 'round_off')"
        },
    )  # fmt: skip

    # What was read is never changed. A call's row gets its real cost after the answer arrives.
    op.execute("GRANT SELECT, INSERT, UPDATE ON llm_calls TO mizan_app")
    op.execute(
        "GRANT SELECT, INSERT ON extraction_runs, extracted_fields, extracted_lines TO mizan_app"
    )
    op.execute(
        "GRANT SELECT, INSERT, UPDATE ON purchase_orders, po_lines, goods_receipts, grn_lines,"
        " invoices, invoice_lines TO mizan_app"
    )

    # Documents whose pages were saved before there was an AI step.
    op.execute("""
        UPDATE jobs SET status = 'queued', max_attempts = attempts + 5, run_after = now()
        WHERE type = 'ingest' AND status = 'done'
    """)
    op.execute("UPDATE documents SET status = 'uploaded' WHERE status = 'processing'")


def downgrade() -> None:
    for table in (
        "invoice_lines", "grn_lines", "po_lines", "invoices", "goods_receipts", "purchase_orders",
        "extracted_lines", "extracted_fields", "extraction_runs", "llm_calls",
    ):  # fmt: skip
        op.drop_table(table)
    op.execute("""
        UPDATE documents SET status = 'processing' WHERE status IN ('extracted', 'needs_review')
    """)
    for column in ("type_chosen_at", "type_chosen_by", "detected_type"):
        op.drop_column("documents", column)
