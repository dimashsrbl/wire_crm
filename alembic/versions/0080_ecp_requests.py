"""Форма ECP (предложение технологического изменения).

Revision ID: 0080_ecp_requests
Revises: 0079_ts_photos
Create Date: 2026-10-09
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0080_ecp_requests"
down_revision = "0079_ts_photos"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ecp_requests",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("number", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="draft"),
        sa.Column("creator_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("project_name", sa.String(length=256), nullable=False, server_default=""),
        sa.Column("product", sa.String(length=512), nullable=False, server_default=""),
        sa.Column("component", sa.String(length=512), nullable=False, server_default=""),
        sa.Column("drawing", sa.String(length=512), nullable=False, server_default=""),
        sa.Column("assembly", sa.String(length=512), nullable=False, server_default=""),
        sa.Column("classification", sa.String(length=16), nullable=False, server_default=""),
        sa.Column("reason", sa.Text(), nullable=False, server_default=""),
        sa.Column("proposal", sa.Text(), nullable=False, server_default=""),
        sa.Column("quality_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("warehouse_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("procurement_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("pm_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("tech_dir_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("quality_quarantine", sa.Boolean(), nullable=True),
        sa.Column("quality_receiving", sa.Boolean(), nullable=True),
        sa.Column("quality_qty", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("quality_signed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("warehouse_in_stock", sa.Boolean(), nullable=True),
        sa.Column("warehouse_qty", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("warehouse_signed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("procurement_on_order", sa.Boolean(), nullable=True),
        sa.Column("procurement_qty", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("procurement_signed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("pm_development", sa.Boolean(), nullable=True),
        sa.Column("pm_production", sa.Boolean(), nullable=True),
        sa.Column("pm_ordering", sa.Boolean(), nullable=True),
        sa.Column("pm_comment", sa.Text(), nullable=False, server_default=""),
        sa.Column("pm_signed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("td_approved", sa.Boolean(), nullable=True),
        sa.Column("td_comment", sa.Text(), nullable=False, server_default=""),
        sa.Column("td_signed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["creator_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["quality_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["warehouse_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["procurement_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["pm_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["tech_dir_id"], ["users.id"]),
        sa.UniqueConstraint("number", name="uq_ecp_number"),
    )
    op.create_index("idx_ecp_status", "ecp_requests", ["status", "updated_at"])
    op.create_index("idx_ecp_creator", "ecp_requests", ["creator_id"])


def downgrade() -> None:
    op.drop_index("idx_ecp_creator", table_name="ecp_requests")
    op.drop_index("idx_ecp_status", table_name="ecp_requests")
    op.drop_table("ecp_requests")
