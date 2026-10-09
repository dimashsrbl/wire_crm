"""NCR reports table."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect
from sqlalchemy.dialects import postgresql

revision = "0024_ncr_reports"
down_revision = "0023_pr_line_logistics_assignee"
branch_labels = None
depends_on = None


def _has_table(name: str) -> bool:
    return name in inspect(op.get_bind()).get_table_names()


def upgrade() -> None:
    if _has_table("ncr_reports"):
        return
    op.create_table(
        "ncr_reports",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("number_suffix", sa.String(32), nullable=False),
        sa.Column("display_number", sa.String(64), nullable=False),
        sa.Column("year_yy", sa.String(2), nullable=False),
        sa.Column("project_name", sa.String(256), nullable=False, server_default=""),
        sa.Column("product_name", sa.String(512), nullable=False, server_default=""),
        sa.Column("part_number", sa.String(256), nullable=False, server_default=""),
        sa.Column("serial_number", sa.String(256), nullable=False, server_default=""),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("illustration_path", sa.String(512), nullable=True),
        sa.Column("illustration_name", sa.String(256), nullable=True),
        sa.Column("similar_defect", sa.String(8), nullable=True),
        sa.Column("similar_qty", sa.String(64), nullable=True),
        sa.Column("detection_stage", sa.String(256), nullable=True),
        sa.Column("has_tag", sa.String(8), nullable=True),
        sa.Column("quarantine", sa.String(8), nullable=True),
        sa.Column("supplier_issue", sa.String(8), nullable=True),
        sa.Column("car_number", sa.String(128), nullable=True),
        sa.Column("identification_remarks", sa.Text(), nullable=True),
        sa.Column("cause_operator", sa.String(8), nullable=True),
        sa.Column("cause_equipment", sa.String(8), nullable=True),
        sa.Column("cause_drawing", sa.String(8), nullable=True),
        sa.Column("cause_supplier", sa.String(8), nullable=True),
        sa.Column("cause_storage", sa.String(8), nullable=True),
        sa.Column("cause_other", sa.String(8), nullable=True),
        sa.Column("cause_remarks", sa.Text(), nullable=True),
        sa.Column("root_cause_analysis", sa.Text(), nullable=True),
        sa.Column("corrective_requirements", sa.Text(), nullable=True),
        sa.Column("disp_concession", sa.String(8), nullable=True),
        sa.Column("disp_concession_qty", sa.String(64), nullable=True),
        sa.Column("disp_concession_doc", sa.String(128), nullable=True),
        sa.Column("disp_rework", sa.String(8), nullable=True),
        sa.Column("disp_rework_qty", sa.String(64), nullable=True),
        sa.Column("disp_rework_doc", sa.String(128), nullable=True),
        sa.Column("disp_scrap", sa.String(8), nullable=True),
        sa.Column("disp_scrap_qty", sa.String(64), nullable=True),
        sa.Column("disp_scrap_doc", sa.String(128), nullable=True),
        sa.Column("disp_mfg", sa.String(8), nullable=True),
        sa.Column("disp_mfg_qty", sa.String(64), nullable=True),
        sa.Column("disp_mfg_doc", sa.String(128), nullable=True),
        sa.Column("disp_ecp", sa.String(8), nullable=True),
        sa.Column("disp_ecp_qty", sa.String(64), nullable=True),
        sa.Column("disp_ecp_doc", sa.String(128), nullable=True),
        sa.Column("actions_completed", sa.String(8), nullable=True),
        sa.Column("register_updated", sa.String(8), nullable=True),
        sa.Column("status", sa.String(32), nullable=False, server_default="tech_assign"),
        sa.Column("creator_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("closer_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("tech_assignee_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("tech_assigned_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("tech_submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("display_number", name="uq_ncr_display_number"),
    )
    op.create_index("idx_ncr_status", "ncr_reports", ["status", "updated_at"])
    op.create_index("idx_ncr_creator", "ncr_reports", ["creator_id", "created_at"])


def downgrade() -> None:
    if _has_table("ncr_reports"):
        op.drop_table("ncr_reports")
