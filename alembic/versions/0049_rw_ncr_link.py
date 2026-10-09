"""Rework: link to NCR.

Revision ID: 0049_rw_ncr_link
Revises: 0048_rework_requests
Create Date: 2026-08-06
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0049_rw_ncr_link"
down_revision = "0048_rework_requests"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "rework_requests",
        sa.Column("ncr_id", UUID(as_uuid=True), sa.ForeignKey("ncr_reports.id", ondelete="SET NULL"), nullable=True),
    )
    op.create_index("idx_rw_ncr", "rework_requests", ["ncr_id"])


def downgrade() -> None:
    op.drop_index("idx_rw_ncr", table_name="rework_requests")
    op.drop_column("rework_requests", "ncr_id")
