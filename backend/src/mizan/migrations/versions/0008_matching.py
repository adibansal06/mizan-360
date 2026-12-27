"""The policy of each client, the results of matching, cases and decisions.

Revision ID: 0008
Revises: 0007
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

from mizan.migrations.isolation import isolate

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | None = None
depends_on: str | None = None

Column = sa.Column[object]

_OUTCOMES = (
    "('MATCHED', 'MATCHED_WITHIN_TOLERANCE', 'NEEDS_REVIEW', 'INCOMPLETE', 'MISMATCH', 'HOLD')"
)

# docs/RECONCILIATION_POLICY.md section 3, on the day of this migration. New clients get theirs
# from mizan.policy_config.
_DEFAULTS = (
    '{"price_pct": "1", "price_abs": "50.00", "line_abs": "1.00", "total_abs": "1.00",'
    ' "qty_tol": "0", "dup_amount_pct": "1", "dup_days": "7"}'
)


def _needs(name: str, kind: object, **options: object) -> Column:
    return sa.Column(name, kind, nullable=False, **options)  # type: ignore[arg-type]


def _optional(kind: object, *names: str) -> list[Column]:
    return [sa.Column(name, kind) for name in names]  # type: ignore[arg-type]


def _now(name: str = "created_at") -> Column:
    return _needs(name, sa.DateTime(timezone=True), server_default=sa.func.now())


def _table(
    name: str,
    *columns: Column,
    links: dict[str, str],
    unique: tuple[tuple[str, ...], ...] = (),
    checks: dict[str, str] | None = None,
) -> None:
    """A client-owned table. `links`: column -> table, always including the client."""
    op.create_table(
        name,
        _needs("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()")),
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
    for columns_ in unique:
        key = ["org_id", *columns_]
        op.create_unique_constraint(op.f(f"uq_{name}_{'_'.join(key)}"), name, key)


def upgrade() -> None:
    _table(
        "rule_configs",
        _needs("version", sa.Integer()),
        _needs("params", JSONB()),
        _needs("is_system_default", sa.Boolean()),
        sa.Column("created_by", sa.Uuid()),
        sa.Column("reason", sa.Text()),
        sa.Column("diff_from_previous", JSONB(none_as_null=True)),
        _now("activated_at"),
        links={"created_by": "users"},
        unique=(("version",),),
        checks={
            "version": "version >= 1",
            "only_the_default_has_no_author": "is_system_default = (version = 1)"
            " AND is_system_default = (created_by IS NULL)",
        },
    )
    op.execute(
        "INSERT INTO rule_configs (org_id, version, params, is_system_default)"  # noqa: S608
        f" SELECT id, 1, '{_DEFAULTS}'::jsonb, true FROM orgs"
    )

    _table(
        "reconciliation_runs",
        _needs("invoice_id", sa.Uuid()),
        _needs("run_no", sa.Integer()),
        _needs("rule_config_id", sa.Uuid()),
        _needs("outcome", sa.Text()),
        _needs("snapshot", JSONB()),
        _needs("snapshot_hash", sa.Text()),
        _needs("engine_version", sa.Text()),
        _needs("limits", JSONB()),
        _needs("not_checked", JSONB()),
        _now(),
        links={"invoice_id": "invoices", "rule_config_id": "rule_configs"},
        unique=(("invoice_id", "run_no"), ("invoice_id", "id")),
        checks={"outcome": f"outcome IN {_OUTCOMES}"},
    )
    _table(
        "line_results",
        _needs("run_id", sa.Uuid()),
        _needs("line", sa.Integer()),
        _needs("invoice_line_id", sa.Uuid()),
        sa.Column("po_line_id", sa.Uuid()),
        *_optional(sa.Text(), "po_line", "mode", "outcome"),
        *_optional(
            sa.Numeric(), "ordered", "accepted", "invoiced", "invoiced_before", "order_price",
            "invoice_price",
        ),
        _needs("receipts", JSONB()),
        links={
            "run_id": "reconciliation_runs",
            "invoice_line_id": "invoice_lines",
            "po_line_id": "po_lines",
        },
        unique=(("run_id", "line"),),
        checks={
            "mode": "mode IN ('three_way', 'two_way')",
            "outcome": f"outcome IN {_OUTCOMES}",
        },
    )  # fmt: skip
    _table(
        "discrepancies",
        _needs("run_id", sa.Uuid()),
        _needs("position", sa.Integer()),
        sa.Column("line", sa.Integer()),
        _needs("outcome", sa.Text()),
        sa.Column("rule_id", sa.Text()),
        sa.Column("code", sa.Text()),
        _needs("rule_version", sa.Text()),
        _needs("values", JSONB()),
        sa.Column("difference", sa.Numeric()),
        _needs("limits", JSONB()),
        _needs("sentence", sa.Text()),
        links={"run_id": "reconciliation_runs"},
        unique=(("run_id", "position"),),
        checks={
            "outcome": f"outcome IN {_OUTCOMES}",
            "rule_or_code": "num_nonnulls(rule_id, code) >= 1",
        },
    )
    _table(
        "cases",
        _needs("invoice_id", sa.Uuid()),
        _needs("status", sa.Text(), server_default="open"),
        _now(),
        _now("updated_at"),
        links={"invoice_id": "invoices"},
        unique=(("invoice_id",),),
        checks={"status": "status IN ('open', 'decided')"},
    )
    _table(
        "approvals",
        _needs("case_id", sa.Uuid()),
        _needs("invoice_id", sa.Uuid()),
        _needs("run_id", sa.Uuid()),
        _needs("decision", sa.Text()),
        _needs("reason", sa.Text()),
        _needs("decided_by", sa.Uuid()),
        _now(),
        links={"case_id": "cases", "decided_by": "users"},
        checks={"decision": "decision IN ('hold', 'reject')", "reason": "btrim(reason) <> ''"},
    )
    op.create_foreign_key(
        op.f("fk_approvals_org_id_invoice_id_run_id_reconciliation_runs"),
        "approvals", "reconciliation_runs",
        ["org_id", "invoice_id", "run_id"], ["org_id", "invoice_id", "id"],
    )  # fmt: skip
    op.create_index(
        "uq_approvals_one_final", "approvals", ["org_id", "invoice_id"],
        unique=True, postgresql_where=sa.text("decision <> 'hold'"),
    )  # fmt: skip

    # Only a case ever changes. The rest is history.
    op.execute(
        "GRANT SELECT, INSERT ON rule_configs, reconciliation_runs, line_results, discrepancies,"
        " approvals TO mizan_app"
    )
    op.execute("GRANT SELECT, INSERT, UPDATE ON cases TO mizan_app")


def downgrade() -> None:
    for table in (
        "approvals", "cases", "discrepancies", "line_results", "reconciliation_runs",
        "rule_configs",
    ):  # fmt: skip
        op.drop_table(table)
