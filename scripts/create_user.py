"""CLI: создать пользователя CRM."""
from __future__ import annotations

import argparse
import uuid

from backend.db import SessionLocal, init_db
from backend.models.orm import Department
from backend.users import create_user, get_user_by_login
from sqlalchemy import select


def main() -> None:
    parser = argparse.ArgumentParser(description="Создать пользователя WireTech CRM")
    parser.add_argument("login")
    parser.add_argument("password")
    parser.add_argument("--name", default="")
    parser.add_argument("--role", default="employee", choices=["employee", "head", "management", "admin"])
    parser.add_argument("--department", default="", help="Код отдела (warehouse, otk, ...)")
    args = parser.parse_args()

    init_db()
    db = SessionLocal()
    try:
        dept_id = None
        if args.department:
            dept = db.scalar(select(Department).where(Department.code == args.department))
            if not dept:
                raise SystemExit(f"Отдел {args.department} не найден")
            dept_id = dept.id
        user = create_user(
            db,
            login=args.login,
            password=args.password,
            display_name=args.name or args.login,
            role=args.role,
            department_id=dept_id,
        )
        print(f"Создан: {user.login} ({user.id})")
    finally:
        db.close()


if __name__ == "__main__":
    main()
