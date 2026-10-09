"""NCR register sequence table."""

from alembic import op
import sqlalchemy as sa


revision = "0062_ncr_register_seq"
down_revision = "0061_deletion_requests"
branch_labels = None
depends_on = None


def _tables() -> set[str]:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    return set(insp.get_table_names())


def upgrade() -> None:
    if "ncr_number_seq" not in _tables():
        op.create_table(
            "ncr_number_seq",
            sa.Column("year_yy", sa.String(length=2), nullable=False),
            sa.Column("last_number", sa.Integer(), nullable=False, server_default="0"),
            sa.PrimaryKeyConstraint("year_yy"),
        )

    bind = op.get_bind()
    if "ncr_reports" in _tables():
        rows = bind.execute(
            sa.text("SELECT year_yy, number_suffix FROM ncr_reports WHERE year_yy IS NOT NULL")
        ).fetchall()
        by_year: dict[str, int] = {}
        import re

        for yy, suffix in rows:
            if not yy:
                continue
            digits = re.sub(r"\D", "", (suffix or "").strip())
            if not digits:
                continue
            try:
                val = int(digits)
            except ValueError:
                continue
            by_year[str(yy)[-2:]] = max(by_year.get(str(yy)[-2:], 0), val)
        for yy, last_n in by_year.items():
            bind.execute(
                sa.text(
                    "INSERT INTO ncr_number_seq (year_yy, last_number) VALUES (:yy, :n) "
                    "ON CONFLICT (year_yy) DO UPDATE SET last_number = GREATEST(ncr_number_seq.last_number, EXCLUDED.last_number)"
                ),
                {"yy": yy, "n": last_n},
            )


def downgrade() -> None:
    if "ncr_number_seq" in _tables():
        op.drop_table("ncr_number_seq")
