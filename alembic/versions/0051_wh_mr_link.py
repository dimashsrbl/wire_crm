"""WH requests: optional link to MR (ПЗ), rework_id nullable.

Revision ID: 0051_wh_mr_link
Revises: 0050_wh_requests
Create Date: 2026-08-07
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0051_wh_mr_link"
down_revision = "0050_wh_requests"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("wh_requests", "rework_id", existing_type=UUID(as_uuid=True), nullable=True)
    op.add_column(
        "wh_requests",
        sa.Column("mr_id", UUID(as_uuid=True), sa.ForeignKey("mr_requests.id", ondelete="CASCADE"), nullable=True),
    )
    op.create_index("idx_wh_mr", "wh_requests", ["mr_id"])


def downgrade() -> None:
    op.drop_index("idx_wh_mr", table_name="wh_requests")
    op.drop_column("wh_requests", "mr_id")
    op.alter_column("wh_requests", "rework_id", existing_type=UUID(as_uuid=True), nullable=False)
