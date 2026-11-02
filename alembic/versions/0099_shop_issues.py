"""Выдача цеха: вещи, проекты и журнал.

Revision ID: 0099_shop_issues
Revises: 0098_stock_catalog
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0099_shop_issues"
down_revision = "0098_stock_catalog"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "shop_goods",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("name", sa.String(512), nullable=False),
        sa.Column("name_key", sa.String(512), nullable=False),
        sa.Column("unit", sa.String(64), nullable=False, server_default=""),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_by_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("name_key", name="uq_shop_goods_name"),
    )
    op.create_table(
        "shop_projects",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("name", sa.String(256), nullable=False),
        sa.Column("name_key", sa.String(256), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("name_key", name="uq_shop_projects_name"),
    )
    op.create_table(
        "shop_issues",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("good_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("shop_goods.id", ondelete="SET NULL"), nullable=True),
        sa.Column("item_name", sa.String(512), nullable=False),
        sa.Column("qty", sa.Numeric(18, 3), nullable=False),
        sa.Column("unit", sa.String(64), nullable=False, server_default=""),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("shop_projects.id", ondelete="SET NULL"), nullable=True),
        sa.Column("project_name", sa.String(256), nullable=False),
        sa.Column("worker_face_id", sa.String(64), nullable=False, server_default=""),
        sa.Column("worker_name", sa.String(256), nullable=False),
        sa.Column("issuer_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_by_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("idx_shop_issues_created", "shop_issues", ["created_at"])
    op.create_index("idx_shop_issues_project", "shop_issues", ["project_name"])
    op.create_index("idx_shop_issues_worker", "shop_issues", ["worker_name"])


def downgrade() -> None:
    op.drop_index("idx_shop_issues_worker", table_name="shop_issues")
    op.drop_index("idx_shop_issues_project", table_name="shop_issues")
    op.drop_index("idx_shop_issues_created", table_name="shop_issues")
    op.drop_table("shop_issues")
    op.drop_table("shop_projects")
    op.drop_table("shop_goods")
