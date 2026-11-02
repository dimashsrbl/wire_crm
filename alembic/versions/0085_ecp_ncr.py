"""Связь ECP с NCR.

Revision ID: 0085_ecp_ncr
Revises: 0084_devcon_ncr
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0085_ecp_ncr"
down_revision = "0084_devcon_ncr"
branch_labels = None
depends_on = None


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    cols = {c["name"] for c in insp.get_columns("ecp_requests")}
    if "ncr_id" in cols:
        return
    op.add_column("ecp_requests", sa.Column("ncr_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.create_foreign_key("fk_ecp_ncr", "ecp_requests", "ncr_reports", ["ncr_id"], ["id"], ondelete="SET NULL")
    op.create_index("idx_ecp_ncr", "ecp_requests", ["ncr_id"], unique=True)


def downgrade() -> None:
    op.drop_index("idx_ecp_ncr", table_name="ecp_requests")
    op.drop_constraint("fk_ecp_ncr", "ecp_requests", type_="foreignkey")
    op.drop_column("ecp_requests", "ncr_id")
