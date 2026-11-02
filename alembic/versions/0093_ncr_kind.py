"""NCR: внутренний / внешний.

Revision ID: 0093_ncr_kind
Revises: 0092_user_statuses
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0093_ncr_kind"
down_revision = "0092_user_statuses"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "ncr_reports",
        sa.Column("ncr_kind", sa.String(16), nullable=False, server_default="internal"),
    )
    op.create_index("idx_ncr_kind", "ncr_reports", ["ncr_kind"])


def downgrade() -> None:
    op.drop_index("idx_ncr_kind", table_name="ncr_reports")
    op.drop_column("ncr_reports", "ncr_kind")
