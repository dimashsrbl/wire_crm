"""Связь DEV-CON с NCR.

Revision ID: 0084_devcon_ncr
Revises: 0083_devcon
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0084_devcon_ncr"
down_revision = "0083_devcon"
branch_labels = None
depends_on = None


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    cols = {c["name"] for c in insp.get_columns("devcon_requests")}
    if "ncr_id" not in cols:
        op.add_column(
            "devcon_requests",
            sa.Column("ncr_id", postgresql.UUID(as_uuid=True), nullable=True),
        )
        op.create_foreign_key(
            "fk_devcon_ncr",
            "devcon_requests",
            "ncr_reports",
            ["ncr_id"],
            ["id"],
            ondelete="SET NULL",
        )
        op.create_index("idx_devcon_ncr", "devcon_requests", ["ncr_id"], unique=True)


def downgrade() -> None:
    op.drop_index("idx_devcon_ncr", table_name="devcon_requests")
    op.drop_constraint("fk_devcon_ncr", "devcon_requests", type_="foreignkey")
    op.drop_column("devcon_requests", "ncr_id")
