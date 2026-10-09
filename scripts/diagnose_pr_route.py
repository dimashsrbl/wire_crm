"""Diagnose and repair PR approval job_position holders."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import select, text
from sqlalchemy.orm import selectinload

from backend.db import SessionLocal, init_db
from backend.models.orm import ApprovalRouteStep, ApprovalRouteTemplate, JobPosition, User
from backend.services.approval_service import ensure_pr_approval_route, get_route


def main() -> None:
    init_db()
    db = SessionLocal()
    try:
        ensure_pr_approval_route(db)
        positions = db.scalars(select(JobPosition).order_by(JobPosition.sort_order)).all()
        print("=== job_positions ===")
        for p in positions:
            holder = db.get(User, p.default_user_id) if p.default_user_id else None
            print(f"  {p.code}: holder={holder.display_name if holder else 'NONE'} active={holder.is_active if holder else '-'}")

        tpl = db.scalar(
            select(ApprovalRouteTemplate)
            .where(ApprovalRouteTemplate.document_type == "pr")
            .options(selectinload(ApprovalRouteTemplate.steps).selectinload(ApprovalRouteStep.position))
        )
        print("=== route steps ===")
        if not tpl:
            print("  NO TEMPLATE")
            return
        for s in sorted(tpl.steps, key=lambda x: (x.sort_order, x.step_key)):
            if not s.is_active:
                continue
            pos = s.position
            holder = None
            if pos and pos.default_user_id:
                holder = db.get(User, pos.default_user_id)
            print(
                f"  {s.step_key} mode={s.assignee_mode} pos={pos.code if pos else None} "
                f"holder={holder.display_name if holder else 'NONE'}"
            )

        print("=== users (active) ===")
        for u in db.scalars(select(User).where(User.is_active.is_(True)).order_by(User.display_name)):
            print(f"  id={u.id} name={u.display_name!r} title={u.job_title!r} role={u.role}")

        # Auto-heal: if a position step has no holder, try match by job_title / display heuristics
        users = db.scalars(select(User).where(User.is_active.is_(True))).all()
        title_hints = {
            "process_engineer": ("технолог", "process", "инженер-технолог"),
            "project_manager": ("проектн", "project manager", "pm", "проджект"),
            "technical_director": ("техническ", "technical director", "техдир"),
            "head_of_finance": ("финанс", "finance"),
            "ceo": ("генеральн", "ceo", "гендиректор"),
            "procurement": ("закуп", "procurement"),
        }
        fixed = []
        for p in positions:
            if p.default_user_id:
                continue
            hints = title_hints.get(p.code) or ()
            match = None
            for u in users:
                blob = f"{u.job_title or ''} {u.display_name or ''}".lower()
                if any(h in blob for h in hints):
                    match = u
                    break
            if match:
                p.default_user_id = match.id
                fixed.append(f"{p.code} -> {match.display_name}")
        if fixed:
            db.commit()
            print("=== auto-assigned ===")
            for line in fixed:
                print(" ", line)
        else:
            print("=== auto-assigned: nothing (no title matches) ===")
            missing_codes = [p.code for p in positions if not p.default_user_id]
            print("=== still empty holders ===", ", ".join(missing_codes) or "none")

        route = get_route(db, "pr")
        print("=== active steps count ===", len(route["steps"]))
    finally:
        db.close()


if __name__ == "__main__":
    main()
