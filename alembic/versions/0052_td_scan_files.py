"""DR/RW: path for technical director paper signature scan (uploaded by initiator).

Revision ID: 0052_td_scan_files
Revises: 0051_wh_mr_link
Create Date: 2026-08-10
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0052_td_scan_files"
down_revision = "0051_wh_mr_link"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("dr_requests", sa.Column("td_scan_path", sa.String(length=512), nullable=True))
    op.add_column("dr_requests", sa.Column("td_scan_name", sa.String(length=256), nullable=True))
    op.add_column("rework_requests", sa.Column("td_scan_path", sa.String(length=512), nullable=True))
    op.add_column("rework_requests", sa.Column("td_scan_name", sa.String(length=256), nullable=True))


def downgrade() -> None:
    op.drop_column("rework_requests", "td_scan_name")
    op.drop_column("rework_requests", "td_scan_path")
    op.drop_column("dr_requests", "td_scan_name")
    op.drop_column("dr_requests", "td_scan_path")
