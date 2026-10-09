"""PR request_no for Excel D6 (procurement registry number)."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "0022_pr_request_no"
down_revision = "0021_pr_kp_offers"
branch_labels = None
depends_on = None


def _has_column(table: str, column: str) -> bool:
    cols = {c["name"] for c in inspect(op.get_bind()).get_columns(table)}
    return column in cols


def upgrade() -> None:
    if not _has_column("purchase_requisitions", "request_no"):
        op.add_column(
            "purchase_requisitions",
            sa.Column("request_no", sa.String(64), nullable=True),
        )


def downgrade() -> None:
    if _has_column("purchase_requisitions", "request_no"):
        op.drop_column("purchase_requisitions", "request_no")
