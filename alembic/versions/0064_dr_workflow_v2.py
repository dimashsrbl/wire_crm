"""DR workflow: division, PDF deliverables, configurator step."""

from alembic import op
import sqlalchemy as sa


revision = "0064_dr_workflow_v2"
down_revision = "0063_document_edit_requests"
branch_labels = None
depends_on = None


def _columns(table: str) -> set[str]:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    return {c["name"] for c in insp.get_columns(table)}


def upgrade() -> None:
    if "dr_lines" in sa.inspect(op.get_bind()).get_table_names():
        if "division" not in _columns("dr_lines"):
            op.add_column(
                "dr_lines",
                sa.Column("division", sa.String(length=128), nullable=False, server_default=""),
            )

    if "dr_attachments" in sa.inspect(op.get_bind()).get_table_names():
        if "kind" not in _columns("dr_attachments"):
            op.add_column(
                "dr_attachments",
                sa.Column("kind", sa.String(length=32), nullable=False, server_default="appendix_a"),
            )

    if "dr_requests" in sa.inspect(op.get_bind()).get_table_names():
        if "configurator_id" not in _columns("dr_requests"):
            op.add_column(
                "dr_requests",
                sa.Column("configurator_id", sa.UUID(), nullable=True),
            )
            op.create_foreign_key(
                "fk_dr_requests_configurator",
                "dr_requests",
                "users",
                ["configurator_id"],
                ["id"],
            )


def downgrade() -> None:
    if "dr_requests" in sa.inspect(op.get_bind()).get_table_names():
        if "configurator_id" in _columns("dr_requests"):
            op.drop_constraint("fk_dr_requests_configurator", "dr_requests", type_="foreignkey")
            op.drop_column("dr_requests", "configurator_id")
    if "dr_attachments" in sa.inspect(op.get_bind()).get_table_names():
        if "kind" in _columns("dr_attachments"):
            op.drop_column("dr_attachments", "kind")
    if "dr_lines" in sa.inspect(op.get_bind()).get_table_names():
        if "division" in _columns("dr_lines"):
            op.drop_column("dr_lines", "division")
