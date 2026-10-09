"""Partners, contacts, contracts and links to KP/payments."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect

revision = "0030_partners"
down_revision = "0029_user_email"
branch_labels = None
depends_on = None


def _tables() -> set[str]:
    return set(inspect(op.get_bind()).get_table_names())


def _columns(table: str) -> set[str]:
    return {column["name"] for column in inspect(op.get_bind()).get_columns(table)}


def _indexes(table: str) -> set[str]:
    return {idx["name"] for idx in inspect(op.get_bind()).get_indexes(table)}


def _foreign_keys(table: str) -> set[str]:
    return {fk["name"] for fk in inspect(op.get_bind()).get_foreign_keys(table)}


def upgrade() -> None:
    tables = _tables()
    if "partners" not in tables:
        op.create_table(
            "partners",
            sa.Column("id", sa.UUID(), primary_key=True, nullable=False),
            sa.Column("name", sa.String(length=256), nullable=False),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column("phone", sa.String(length=128), nullable=True),
            sa.Column("email", sa.String(length=256), nullable=True),
            sa.Column("website", sa.String(length=512), nullable=True),
            sa.Column("address", sa.Text(), nullable=True),
            sa.Column("bin_code", sa.String(length=32), nullable=True),
            sa.Column("bank_name", sa.String(length=256), nullable=True),
            sa.Column("iik", sa.String(length=64), nullable=True),
            sa.Column("bik", sa.String(length=32), nullable=True),
            sa.Column("notes", sa.Text(), nullable=True),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        )
    if "idx_partners_name" not in _indexes("partners"):
        op.create_index("idx_partners_name", "partners", ["name"])
    if "idx_partners_status" not in _indexes("partners"):
        op.create_index("idx_partners_status", "partners", ["is_active", "name"])

    if "partner_contacts" not in tables:
        op.create_table(
            "partner_contacts",
            sa.Column("id", sa.UUID(), primary_key=True, nullable=False),
            sa.Column("partner_id", sa.UUID(), sa.ForeignKey("partners.id", ondelete="CASCADE"), nullable=False),
            sa.Column("full_name", sa.String(length=256), nullable=False),
            sa.Column("job_title", sa.String(length=128), nullable=True),
            sa.Column("phone", sa.String(length=128), nullable=True),
            sa.Column("email", sa.String(length=256), nullable=True),
            sa.Column("note", sa.Text(), nullable=True),
            sa.Column("is_primary", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        )
    if "idx_partner_contacts_partner" not in _indexes("partner_contacts"):
        op.create_index("idx_partner_contacts_partner", "partner_contacts", ["partner_id", "sort_order"])

    if "partner_contracts" not in tables:
        op.create_table(
            "partner_contracts",
            sa.Column("id", sa.UUID(), primary_key=True, nullable=False),
            sa.Column("partner_id", sa.UUID(), sa.ForeignKey("partners.id", ondelete="CASCADE"), nullable=False),
            sa.Column("number", sa.String(length=128), nullable=False, server_default=""),
            sa.Column("title", sa.String(length=256), nullable=True),
            sa.Column("signed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("valid_until", sa.DateTime(timezone=True), nullable=True),
            sa.Column("status", sa.String(length=32), nullable=False, server_default="draft"),
            sa.Column("file_path", sa.String(length=512), nullable=True),
            sa.Column("file_name", sa.String(length=256), nullable=True),
            sa.Column("notes", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        )
    if "idx_partner_contracts_partner" not in _indexes("partner_contracts"):
        op.create_index("idx_partner_contracts_partner", "partner_contracts", ["partner_id", "created_at"])

    pr_kp_cols = _columns("pr_kp_offers")
    if "partner_id" not in pr_kp_cols:
        op.add_column("pr_kp_offers", sa.Column("partner_id", sa.UUID(), nullable=True))
    if "fk_pr_kp_offer_partner" not in _foreign_keys("pr_kp_offers"):
        op.create_foreign_key(
            "fk_pr_kp_offer_partner",
            "pr_kp_offers",
            "partners",
            ["partner_id"],
            ["id"],
            ondelete="SET NULL",
        )

    pr_payment_cols = _columns("pr_payments")
    if "partner_id" not in pr_payment_cols:
        op.add_column("pr_payments", sa.Column("partner_id", sa.UUID(), nullable=True))
    if "fk_pr_payment_partner" not in _foreign_keys("pr_payments"):
        op.create_foreign_key(
            "fk_pr_payment_partner",
            "pr_payments",
            "partners",
            ["partner_id"],
            ["id"],
            ondelete="SET NULL",
        )


def downgrade() -> None:
    fks = _foreign_keys("pr_payments")
    if "fk_pr_payment_partner" in fks:
        op.drop_constraint("fk_pr_payment_partner", "pr_payments", type_="foreignkey")
    if "partner_id" in _columns("pr_payments"):
        op.drop_column("pr_payments", "partner_id")

    fks = _foreign_keys("pr_kp_offers")
    if "fk_pr_kp_offer_partner" in fks:
        op.drop_constraint("fk_pr_kp_offer_partner", "pr_kp_offers", type_="foreignkey")
    if "partner_id" in _columns("pr_kp_offers"):
        op.drop_column("pr_kp_offers", "partner_id")

    if "partner_contracts" in _tables():
        op.drop_index("idx_partner_contracts_partner", table_name="partner_contracts")
        op.drop_table("partner_contracts")
    if "partner_contacts" in _tables():
        op.drop_index("idx_partner_contacts_partner", table_name="partner_contacts")
        op.drop_table("partner_contacts")
    if "partners" in _tables():
        op.drop_index("idx_partners_status", table_name="partners")
        op.drop_index("idx_partners_name", table_name="partners")
        op.drop_table("partners")
