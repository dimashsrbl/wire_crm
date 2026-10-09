"""Cost codes + cost_code на PR + глобальная нумерация регистра."""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from pathlib import Path

import sqlalchemy as sa
from alembic import op
from openpyxl import load_workbook
from sqlalchemy import text

revision = "0028_pr_register_cost"
down_revision = "0027_pr_kp_delivery_days"
branch_labels = None
depends_on = None

REGISTER_XLSX = Path(__file__).resolve().parents[2] / "data" / "docs" / "Register PR.xlsx"
GLOBAL_SEQ_YEAR = 0

STATUS_MAP = {
    "черновик": "draft",
    "на согласовании": "in_approval",
    "одобрено": "approved",
    "в работе": "approved",
    "оплачено": "approved",
    "частично получено": "approved",
    "выполнено": "closed",
    "отменено": "rejected",
    "отклонён": "rejected",
    "отклонен": "rejected",
}


def _columns(table_name: str) -> set[str]:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    return {c["name"] for c in insp.get_columns(table_name)}


def _tables() -> set[str]:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    return set(insp.get_table_names())


def _norm_name(value: str | None) -> str:
    if not value:
        return ""
    return re.sub(r"[\s.]+", "", str(value).lower())


def _parse_pr_number(raw) -> str | None:
    if raw is None:
        return None
    s = str(raw).strip().upper()
    m = re.search(r"P-?(\d+)", s)
    if m:
        return m.group(1).zfill(5)
    if s.isdigit():
        return s.zfill(5)
    return None


def _map_status(raw) -> str:
    if not raw:
        return "closed"
    return STATUS_MAP.get(str(raw).strip().lower(), "closed")


def upgrade() -> None:
    tables = _tables()
    if "pr_cost_codes" not in tables:
        op.create_table(
            "pr_cost_codes",
            sa.Column("code", sa.String(length=64), primary_key=True),
            sa.Column("title", sa.String(length=256), nullable=False, server_default=""),
            sa.Column("description", sa.Text(), nullable=False, server_default=""),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        )

    pr_cols = _columns("purchase_requisitions")
    if "cost_code" not in pr_cols:
        op.add_column("purchase_requisitions", sa.Column("cost_code", sa.String(length=64), nullable=True))
    if "register_comment" not in pr_cols:
        op.add_column("purchase_requisitions", sa.Column("register_comment", sa.Text(), nullable=True))
    if "register_applicant_name" not in pr_cols:
        op.add_column("purchase_requisitions", sa.Column("register_applicant_name", sa.String(length=256), nullable=True))
    if "register_executor_name" not in pr_cols:
        op.add_column("purchase_requisitions", sa.Column("register_executor_name", sa.String(length=256), nullable=True))
    if "from_register_import" not in pr_cols:
        op.add_column(
            "purchase_requisitions",
            sa.Column("from_register_import", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        )

    # FK after table exists
    pr_cols = _columns("purchase_requisitions")
    insp = sa.inspect(op.get_bind())
    fks = {fk["name"] for fk in insp.get_foreign_keys("purchase_requisitions")}
    if "cost_code" in pr_cols and "fk_pr_cost_code" not in fks:
        op.create_foreign_key(
            "fk_pr_cost_code",
            "purchase_requisitions",
            "pr_cost_codes",
            ["cost_code"],
            ["code"],
            ondelete="SET NULL",
        )

    _seed_from_excel()


def _seed_from_excel() -> None:
    if not REGISTER_XLSX.exists():
        # Ensure global seq row exists even without file
        bind = op.get_bind()
        bind.execute(
            text(
                "INSERT INTO pr_number_seq (year, last_number) VALUES (:y, 0) "
                "ON CONFLICT (year) DO NOTHING"
            ),
            {"y": GLOBAL_SEQ_YEAR},
        )
        return

    wb = load_workbook(REGISTER_XLSX, data_only=True)
    bind = op.get_bind()

    # Cost codes
    ws_cc = wb["COST CODE"] if "COST CODE" in wb.sheetnames else None
    max_sort = 0
    if ws_cc is not None:
        for r in range(2, (ws_cc.max_row or 1) + 1):
            code = (ws_cc.cell(r, 1).value or "")
            code = str(code).strip()
            if not code:
                continue
            title = str(ws_cc.cell(r, 2).value or "").strip()
            desc = str(ws_cc.cell(r, 3).value or "").strip()
            max_sort += 1
            bind.execute(
                text(
                    "INSERT INTO pr_cost_codes (code, title, description, is_active, sort_order) "
                    "VALUES (:code, :title, :description, true, :sort_order) "
                    "ON CONFLICT (code) DO UPDATE SET "
                    "title = EXCLUDED.title, description = EXCLUDED.description, "
                    "sort_order = EXCLUDED.sort_order, updated_at = now()"
                ),
                {"code": code[:64], "title": title[:256], "description": desc, "sort_order": max_sort},
            )

    # Fallback creator: prefer admin, else any user
    user_rows = bind.execute(
        text(
            "SELECT id, display_name, first_name, last_name, login, role "
            "FROM users WHERE is_active IS TRUE ORDER BY "
            "CASE WHEN role = 'admin' THEN 0 WHEN role = 'management' THEN 1 ELSE 2 END, display_name"
        )
    ).mappings().all()
    if not user_rows:
        return
    default_creator_id = user_rows[0]["id"]

    def match_user(name: str | None):
        needle = _norm_name(name)
        if not needle:
            return None
        for u in user_rows:
            candidates = [
                u["display_name"],
                f"{u['last_name'] or ''}{u['first_name'] or ''}",
                f"{u['last_name'] or ''} {u['first_name'] or ''}",
                u["login"],
            ]
            for c in candidates:
                if _norm_name(c) and (
                    needle == _norm_name(c)
                    or needle in _norm_name(c)
                    or _norm_name(c) in needle
                ):
                    return u["id"]
        return None

    ws = wb["PR"] if "PR" in wb.sheetnames else None
    max_num = 0
    if ws is not None:
        for r in range(2, (ws.max_row or 1) + 1):
            number = _parse_pr_number(ws.cell(r, 3).value)
            if not number:
                continue
            try:
                max_num = max(max_num, int(number))
            except ValueError:
                pass
            cost_code = str(ws.cell(r, 4).value or "").strip() or None
            if cost_code:
                # ensure FK target exists
                bind.execute(
                    text(
                        "INSERT INTO pr_cost_codes (code, title, description, is_active, sort_order) "
                        "VALUES (:code, :title, '', true, :sort_order) "
                        "ON CONFLICT (code) DO NOTHING"
                    ),
                    {"code": cost_code[:64], "title": cost_code[:256], "sort_order": max_sort + 1},
                )
            description = ws.cell(r, 5).value
            description = str(description).strip() if description else None
            applicant = str(ws.cell(r, 6).value or "").strip() or None
            executor = str(ws.cell(r, 7).value or "").strip() or None
            status = _map_status(ws.cell(r, 8).value)
            comment = ws.cell(r, 9).value
            comment = str(comment).strip() if comment else None
            raw_date = ws.cell(r, 2).value
            if isinstance(raw_date, datetime):
                created_at = raw_date if raw_date.tzinfo else raw_date.replace(tzinfo=timezone.utc)
            else:
                created_at = datetime.now(timezone.utc)

            creator_id = match_user(applicant) or default_creator_id
            exists = bind.execute(
                text("SELECT id FROM purchase_requisitions WHERE number = :number"),
                {"number": number},
            ).first()
            if exists:
                bind.execute(
                    text(
                        "UPDATE purchase_requisitions SET "
                        "cost_code = COALESCE(:cost_code, cost_code), "
                        "request_reason = COALESCE(NULLIF(:description, ''), request_reason), "
                        "register_comment = COALESCE(:comment, register_comment), "
                        "register_applicant_name = COALESCE(:applicant, register_applicant_name), "
                        "register_executor_name = COALESCE(:executor, register_executor_name), "
                        "from_register_import = true, "
                        "request_no = COALESCE(NULLIF(request_no, ''), :number) "
                        "WHERE number = :number"
                    ),
                    {
                        "number": number,
                        "cost_code": cost_code,
                        "description": description or "",
                        "comment": comment,
                        "applicant": applicant,
                        "executor": executor,
                    },
                )
                continue

            pr_id = str(uuid.uuid4())
            bind.execute(
                text(
                    "INSERT INTO purchase_requisitions ("
                    "id, number, request_no, creator_id, request_reason, status, "
                    "cost_code, register_comment, register_applicant_name, register_executor_name, "
                    "from_register_import, created_at, updated_at"
                    ") VALUES ("
                    ":id, :number, :number, :creator_id, :request_reason, :status, "
                    ":cost_code, :register_comment, :applicant, :executor, "
                    "true, :created_at, :created_at"
                    ")"
                ),
                {
                    "id": pr_id,
                    "number": number,
                    "creator_id": creator_id,
                    "request_reason": description,
                    "status": status,
                    "cost_code": cost_code,
                    "register_comment": comment,
                    "applicant": applicant,
                    "executor": executor,
                    "created_at": created_at,
                },
            )
            # placeholder line so Excel export / UI don't break on empty lines
            bind.execute(
                text(
                    "INSERT INTO purchase_requisition_lines ("
                    "id, requisition_id, sort_order, item_name, specification, unit, quantity, "
                    "price_from, price_to"
                    ") VALUES ("
                    ":id, :pr_id, 0, :item_name, '', '', '1', '', ''"
                    ")"
                ),
                {
                    "id": str(uuid.uuid4()),
                    "pr_id": pr_id,
                    "item_name": (description or f"Импорт регистра P-{number}")[:512],
                },
            )

    # Global sequence at year=0
    bind.execute(
        text(
            "INSERT INTO pr_number_seq (year, last_number) VALUES (:y, :n) "
            "ON CONFLICT (year) DO UPDATE SET last_number = GREATEST(pr_number_seq.last_number, EXCLUDED.last_number)"
        ),
        {"y": GLOBAL_SEQ_YEAR, "n": max_num},
    )


def downgrade() -> None:
    pr_cols = _columns("purchase_requisitions")
    insp = sa.inspect(op.get_bind())
    fks = {fk["name"] for fk in insp.get_foreign_keys("purchase_requisitions")}
    if "fk_pr_cost_code" in fks:
        op.drop_constraint("fk_pr_cost_code", "purchase_requisitions", type_="foreignkey")
    for col in (
        "from_register_import",
        "register_executor_name",
        "register_applicant_name",
        "register_comment",
        "cost_code",
    ):
        if col in pr_cols:
            op.drop_column("purchase_requisitions", col)
    if "pr_cost_codes" in _tables():
        op.drop_table("pr_cost_codes")
    op.get_bind().execute(text("DELETE FROM pr_number_seq WHERE year = :y"), {"y": GLOBAL_SEQ_YEAR})
