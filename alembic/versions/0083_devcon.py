"""Бланк допуска / отклонения DEV-CON.

Revision ID: 0083_devcon
Revises: 0082_meetings
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0083_devcon"
down_revision = "0082_meetings"
branch_labels = None
depends_on = None


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if insp.has_table("devcon_requests"):
        return
    op.create_table(
        "devcon_requests",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("number", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="draft"),
        sa.Column("creator_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("project_name", sa.String(length=256), nullable=False, server_default=""),
        sa.Column("form_rev", sa.String(length=32), nullable=False, server_default="A"),
        sa.Column("priority", sa.String(length=16), nullable=False, server_default=""),
        sa.Column("ncr_number", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("drawing_no", sa.String(length=256), nullable=False, server_default=""),
        sa.Column("drawing_no_2", sa.String(length=256), nullable=False, server_default=""),
        sa.Column("contract_no", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("revision", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("part_description", sa.Text(), nullable=False, server_default=""),
        sa.Column("supplier", sa.String(length=256), nullable=False, server_default=""),
        sa.Column("order_no", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("quantity", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("part_no", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("batch_no", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("reason", sa.Text(), nullable=False, server_default=""),
        sa.Column("classification", sa.String(length=16), nullable=False, server_default=""),
        sa.Column("flags", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("reference_docs", sa.Text(), nullable=False, server_default=""),
        sa.Column("reference_docs_2", sa.Text(), nullable=False, server_default=""),
        sa.Column("preventive_action", sa.Text(), nullable=False, server_default=""),
        sa.Column("rework_planned_date", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("rework_serial", sa.String(length=256), nullable=False, server_default=""),
        sa.Column("procedure_doc_no", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("retrofit_ref", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("design_comments", sa.Text(), nullable=False, server_default=""),
        sa.Column("tech_dir_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("tech_dir_decision", sa.String(length=16), nullable=False, server_default=""),
        sa.Column("tech_dir_comment", sa.Text(), nullable=False, server_default=""),
        sa.Column("tech_dir_signed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("pm_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("pm_decision", sa.String(length=16), nullable=False, server_default=""),
        sa.Column("pm_comment", sa.Text(), nullable=False, server_default=""),
        sa.Column("pm_signed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("workshop_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("workshop_decision", sa.String(length=16), nullable=False, server_default=""),
        sa.Column("workshop_comment", sa.Text(), nullable=False, server_default=""),
        sa.Column("workshop_signed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("industrial_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("industrial_decision", sa.String(length=16), nullable=False, server_default=""),
        sa.Column("industrial_comment", sa.Text(), nullable=False, server_default=""),
        sa.Column("industrial_signed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("design_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("design_decision", sa.String(length=16), nullable=False, server_default=""),
        sa.Column("design_comment", sa.Text(), nullable=False, server_default=""),
        sa.Column("design_signed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("procurement_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("procurement_decision", sa.String(length=16), nullable=False, server_default=""),
        sa.Column("procurement_comment", sa.Text(), nullable=False, server_default=""),
        sa.Column("procurement_signed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("qc_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("qc_decision", sa.String(length=16), nullable=False, server_default=""),
        sa.Column("qc_comment", sa.Text(), nullable=False, server_default=""),
        sa.Column("qc_signed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["creator_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["tech_dir_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["pm_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["workshop_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["industrial_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["design_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["procurement_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["qc_id"], ["users.id"]),
        sa.UniqueConstraint("number", name="uq_devcon_number"),
    )
    op.create_index("idx_devcon_status", "devcon_requests", ["status", "updated_at"])
    op.create_index("idx_devcon_creator", "devcon_requests", ["creator_id"])


def downgrade() -> None:
    op.drop_index("idx_devcon_creator", table_name="devcon_requests")
    op.drop_index("idx_devcon_status", table_name="devcon_requests")
    op.drop_table("devcon_requests")
