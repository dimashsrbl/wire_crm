from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models.orm import ChatChannel, Department, RequestType, SlaRule
from backend.services.chat_service import ensure_member
from backend.users import create_user, get_user_by_login


DEPARTMENTS = [
    ("otk", "ОТК"),
    ("design", "Конструкторы"),
    ("configurator", "Конфигуратор"),
    ("accounting", "Бухгалтерия"),
    ("procurement", "Закуп"),
    ("logistics", "Логистика"),
    ("production", "Цех"),
    ("warehouse", "Склад"),
    ("pm", "Проджект-менеджеры"),
    ("tech", "Технологи"),
    ("management", "Руководство"),
]

REQUEST_TYPES = [
    ("other", "Другое", None, 24),
]

# Старые категории оставлены только для справки; в новых установках не создаются.
LEGACY_REQUEST_TYPES = [
    ("warehouse_issue", "Выдача материалов", "warehouse", 8),
    ("warehouse_receive", "Приёмка на склад", "warehouse", 4),
    ("production_batch", "Запуск партии", "production", 8),
    ("otk_nonconform", "Акт несоответствия", "otk", 8),
    ("design_change", "Изменение чертежа", "design", 16),
    ("tech_process", "Изменение техпроцесса", "tech", 16),
    ("procurement", "Заявка на закуп", "procurement", 16),
    ("invoice", "Счёт на оплату", "accounting", 8),
    ("project_status", "Статус проекта", "pm", 4),
    ("cross_dept", "Межотдельное поручение", None, 24),
]


def seed_departments(db: Session) -> dict[str, uuid.UUID]:
    mapping: dict[str, uuid.UUID] = {}
    for code, name in DEPARTMENTS:
        row = db.scalar(select(Department).where(Department.code == code))
        if not row:
            row = Department(code=code, name=name)
            db.add(row)
            db.flush()
        mapping[code] = row.id
    return mapping


def seed_request_types(db: Session, dept_map: dict[str, uuid.UUID]) -> None:
    for code, name, dept_code, sla in REQUEST_TYPES:
        row = db.scalar(select(RequestType).where(RequestType.code == code))
        if row:
            row.name = name
            row.is_active = True
            continue
        db.add(
            RequestType(
                code=code,
                name=name,
                target_department_id=dept_map.get(dept_code) if dept_code else None,
                default_sla_hours=sla,
                form_schema_json={"fields": []},
                is_active=True,
            )
        )
    # Отключаем только известные legacy-коды; новые типы, добавленные админом, не трогаем
    legacy_codes = {code for code, *_ in LEGACY_REQUEST_TYPES}
    for legacy in db.scalars(select(RequestType).where(RequestType.code.in_(legacy_codes))).all():
        legacy.is_active = False


def seed_sla_rules(db: Session) -> None:
    if db.scalar(select(SlaRule).limit(1)):
        return
    types = db.scalars(select(RequestType)).all()
    for rt in types:
        db.add(
            SlaRule(
                request_type_id=rt.id,
                status=None,
                limit_hours=rt.default_sla_hours,
                warning_pct=75,
                escalate_to_role="management",
            )
        )


def seed_chat_channels(db: Session, dept_map: dict[str, uuid.UUID]) -> None:
    if not db.scalar(select(ChatChannel).where(ChatChannel.type == "general")):
        db.add(ChatChannel(type="general", name="#general"))
        db.flush()

    for code, dept_id in dept_map.items():
        if db.scalar(select(ChatChannel).where(ChatChannel.type == "department", ChatChannel.department_id == dept_id)):
            continue
        db.add(ChatChannel(type="department", name=f"#{code}", department_id=dept_id))


def seed_demo_users(db: Session, dept_map: dict[str, uuid.UUID]) -> None:
    demo = [
        ("director", "director123", "Директор", "management", "management"),
        ("head_wh", "warehouse123", "Начальник склада", "head", "warehouse"),
        ("wh1", "warehouse123", "Кладовщик", "employee", "warehouse"),
        ("head_prod", "production123", "Начальник цеха", "head", "production"),
        ("otk1", "quality123", "Инспектор ОТК", "employee", "otk"),
    ]
    from backend.models.orm import DepartmentHead

    for login, password, name, role, dept in demo:
        if get_user_by_login(db, login):
            continue
        user = create_user(
            db,
            login=login,
            password=password,
            display_name=name,
            role=role,
            department_id=dept_map.get(dept),
        )
        if role == "head" and dept in dept_map:
            db.add(DepartmentHead(department_id=dept_map[dept], user_id=user.id))


def run_seed(db: Session, *, include_demo_users: bool = False) -> None:
    dept_map = seed_departments(db)
    seed_request_types(db, dept_map)
    seed_sla_rules(db)
    seed_chat_channels(db, dept_map)
    if include_demo_users:
        seed_demo_users(db, dept_map)
    db.commit()

    general = db.scalar(select(ChatChannel).where(ChatChannel.type == "general"))
    if general:
        from backend.models.orm import User

        all_users = db.scalars(select(User).where(User.is_active.is_(True))).all()
        for u in all_users:
            ensure_member(db, general.id, u.id)
        for ch in db.scalars(select(ChatChannel).where(ChatChannel.type == "department")).all():
            dept_users = db.scalars(select(User).where(User.department_id == ch.department_id)).all()
            for u in dept_users:
                ensure_member(db, ch.id, u.id)
            for u in db.scalars(select(User).where(User.role.in_(["management", "admin"]))).all():
                ensure_member(db, ch.id, u.id)
    db.commit()
