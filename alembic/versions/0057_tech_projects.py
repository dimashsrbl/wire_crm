"""Tech project names catalog for technologists.

Revision ID: 0057_tech_projects
Revises: 0056_ncr_attachments
Create Date: 2026-08-12
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0057_tech_projects"
down_revision = "0056_ncr_attachments"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "tech_projects",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("name", sa.String(length=256), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_by_id", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.UniqueConstraint("name", name="uq_tech_projects_name"),
    )
    op.create_index("idx_tech_projects_active", "tech_projects", ["is_active", "sort_order", "name"])


def downgrade() -> None:
    op.drop_index("idx_tech_projects_active", table_name="tech_projects")
    op.drop_table("tech_projects")
