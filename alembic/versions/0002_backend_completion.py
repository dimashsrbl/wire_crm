"""Backend completion: SLA state and dynamic form snapshots."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect
from sqlalchemy.dialects import postgresql

revision = "0002_backend_completion"
down_revision = "0001_baseline"
branch_labels = None
depends_on = None


def _columns(table: str) -> set[str]:
    return {column["name"] for column in inspect(op.get_bind()).get_columns(table)}


def _add_if_missing(table: str, column: sa.Column) -> None:
    if column.name not in _columns(table):
        op.add_column(table, column)


def upgrade() -> None:
    _add_if_missing(
        "request_types",
        sa.Column("schema_version", sa.Integer(), nullable=False, server_default="1"),
    )
    _add_if_missing(
        "requests",
        sa.Column(
            "form_schema_snapshot_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("""'{"fields":[]}'::jsonb"""),
        ),
    )
    _add_if_missing(
        "requests",
        sa.Column("form_schema_version", sa.Integer(), nullable=False, server_default="1"),
    )
    _add_if_missing("requests", sa.Column("first_responded_at", sa.DateTime(timezone=True)))
    _add_if_missing("requests", sa.Column("sla_started_at", sa.DateTime(timezone=True)))
    _add_if_missing(
        "requests",
        sa.Column("first_response_escalated", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    _add_if_missing("requests", sa.Column("sla_escalated_at", sa.DateTime(timezone=True)))
    _add_if_missing("requests", sa.Column("sla_rule_id", postgresql.UUID(as_uuid=True)))

    _add_if_missing(
        "sla_rules",
        sa.Column("escalation_pct", sa.Integer(), nullable=False, server_default="150"),
    )
    _add_if_missing(
        "sla_rules",
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    _add_if_missing(
        "sla_rules",
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )

    op.execute(
        """
        UPDATE requests AS r
        SET form_schema_snapshot_json = COALESCE(rt.form_schema_json, '{"fields":[]}'::jsonb),
            form_schema_version = COALESCE(rt.schema_version, 1)
        FROM request_types AS rt
        WHERE r.type_id = rt.id
          AND (r.form_schema_snapshot_json IS NULL OR r.form_schema_snapshot_json = '{}'::jsonb)
        """
    )

    foreign_keys = inspect(op.get_bind()).get_foreign_keys("requests")
    if not any(fk.get("constrained_columns") == ["sla_rule_id"] for fk in foreign_keys):
        op.create_foreign_key(
            "fk_requests_sla_rule",
            "requests",
            "sla_rules",
            ["sla_rule_id"],
            ["id"],
            ondelete="SET NULL",
        )

    checks = {item.get("name") for item in inspect(op.get_bind()).get_check_constraints("sla_rules")}
    if "ck_sla_limit_positive" not in checks:
        op.create_check_constraint("ck_sla_limit_positive", "sla_rules", "limit_hours > 0")
    if "ck_sla_warning_pct" not in checks:
        op.create_check_constraint(
            "ck_sla_warning_pct", "sla_rules", "warning_pct > 0 AND warning_pct < 100"
        )
    if "ck_sla_escalation_pct" not in checks:
        op.create_check_constraint("ck_sla_escalation_pct", "sla_rules", "escalation_pct >= 100")

    indexes = {item["name"] for item in inspect(op.get_bind()).get_indexes("sla_rules")}
    if "uq_sla_type_status" not in indexes:
        op.create_index(
            "uq_sla_type_status",
            "sla_rules",
            ["request_type_id", "status"],
            unique=True,
            postgresql_where=sa.text("request_type_id IS NOT NULL AND status IS NOT NULL"),
        )
    if "uq_sla_type_default" not in indexes:
        op.create_index(
            "uq_sla_type_default",
            "sla_rules",
            ["request_type_id"],
            unique=True,
            postgresql_where=sa.text("request_type_id IS NOT NULL AND status IS NULL"),
        )
    if "uq_sla_global_default" not in indexes:
        op.execute(
            "CREATE UNIQUE INDEX uq_sla_global_default ON sla_rules ((1)) "
            "WHERE request_type_id IS NULL AND status IS NULL"
        )


def downgrade() -> None:
    # The baseline intentionally creates the current schema on a fresh
    # database, while this revision only fills gaps in a legacy stamped
    # database. A generic downgrade cannot know which objects pre-existed and
    # would delete valid baseline columns. Rollback is therefore restore-only.
    raise RuntimeError(
        "Downgrade 0002 отключён: восстановите проверенную резервную копию"
    )
