"""NCR: наименование поставщика (для внешних NCR).

Revision ID: 0094_ncr_supplier_name
Revises: 0093_ncr_kind
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0094_ncr_supplier_name"
down_revision = "0093_ncr_kind"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "ncr_reports",
        sa.Column("supplier_name", sa.String(256), nullable=False, server_default=""),
    )


def downgrade() -> None:
    op.drop_column("ncr_reports", "supplier_name")
