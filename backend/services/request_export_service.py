from __future__ import annotations

import json
import uuid
from datetime import date, datetime, time, timedelta, timezone
from io import BytesIO
from typing import Any, Literal

from fastapi import HTTPException
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from sqlalchemy import false, or_, select
from sqlalchemy.orm import Session, joinedload, selectinload

from backend.access import can_view_request, is_head_of_department
from backend.models.orm import Department, Request, RequestType, RequestWatcher, User

DateField = Literal["created_at", "due_at", "closed_at", "updated_at"]
DateMode = Literal["all", "today", "day", "period"]
InboxScope = Literal[
    "all",
    "assigned",
    "department",
    "to-accept",
    "to-review",
    "my-requests",
    "overdue",
    "escalated",
]

STATUS_LABELS = {
    "draft": "Черновик",
    "submitted": "Отправлено",
    "accepted": "Принято",
    "assigned": "Назначено",
    "in_progress": "В работе",
    "review": "На проверке",
    "revision": "Доработка",
    "completed": "Выполнено",
    "closed": "Закрыто",
    "rejected": "Отклонено",
}
PRIORITY_LABELS = {
    "low": "Низкий",
    "normal": "Обычный",
    "high": "Высокий",
    "urgent": "Срочный",
}
SCOPE_LABELS = {
    "department": "Отдел",
    "person": "Сотрудник",
}
DATE_FIELD_LABELS = {
    "created_at": "Дата создания",
    "due_at": "Срок исполнения",
    "closed_at": "Дата закрытия",
    "updated_at": "Дата обновления",
}

EXPORT_HEADERS = [
    "Номер",
    "Заголовок",
    "Описание",
    "Статус",
    "Приоритет",
    "Тип заявки",
    "Отдел",
    "Назначение",
    "Инициатор",
    "Исполнитель",
    "Руководитель",
    "Создана",
    "Обновлена",
    "Срок исполнения",
    "SLA дедлайн",
    "Закрыта",
    "Просрочена",
    "Эскалирована",
    "Первая реакция",
    "Родительская заявка",
    "Связанный документ",
    "Чек-лист (выполнено/всего)",
    "Комментарии",
    "Вложения",
    "Наблюдатели",
    "Этапы (готово/всего)",
    "Доп. поля формы",
]

MAX_EXPORT_ROWS = 10_000


def _local_tz():
    return datetime.now().astimezone().tzinfo or timezone.utc


def resolve_export_range(
    *,
    date_mode: DateMode,
    day: date | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
) -> tuple[datetime | None, datetime | None]:
    if date_mode == "all":
        return None, None

    tz = _local_tz()

    if date_mode == "today":
        day = datetime.now(tz).date()
    elif date_mode == "day":
        if not day:
            raise HTTPException(status_code=422, detail="Укажите дату")
    elif date_mode == "period":
        if not from_date or not to_date:
            raise HTTPException(status_code=422, detail="Укажите начало и конец периода")
        if from_date > to_date:
            raise HTTPException(status_code=422, detail="Начало периода не может быть позже окончания")
        if (to_date - from_date).days > 730:
            raise HTTPException(status_code=422, detail="Период выгрузки не может превышать 730 дней")
        start = datetime.combine(from_date, time.min, tzinfo=tz).astimezone(timezone.utc)
        end = datetime.combine(to_date + timedelta(days=1), time.min, tzinfo=tz).astimezone(timezone.utc)
        return start, end
    else:
        raise HTTPException(status_code=422, detail="Неизвестный режим даты")

    start = datetime.combine(day, time.min, tzinfo=tz).astimezone(timezone.utc)
    end = datetime.combine(day + timedelta(days=1), time.min, tzinfo=tz).astimezone(timezone.utc)
    return start, end


def apply_visibility_scope(query, user: dict[str, Any]):
    """Ограничивает выборку заявками, которые пользователь реально может видеть."""
    role = user.get("role")
    if role in {"management", "admin"}:
        return query
    uid = uuid.UUID(user["id"])
    watcher_ids = select(RequestWatcher.request_id).where(RequestWatcher.user_id == uid)
    if role == "employee":
        dept_filter = []
        if user.get("department_id"):
            dept = uuid.UUID(user["department_id"])
            dept_filter.append(
                (Request.assignment_scope == "department") & (Request.target_department_id == dept)
            )
        return query.where(
            or_(
                Request.initiator_id == uid,
                Request.assignee_id == uid,
                Request.head_id == uid,
                Request.id.in_(watcher_ids),
                *dept_filter,
            )
        )
    if role == "head" and user.get("department_id"):
        dept = uuid.UUID(user["department_id"])
        return query.where(
            or_(
                Request.target_department_id == dept,
                Request.initiator_id == uid,
                Request.assignee_id == uid,
                Request.head_id == uid,
                Request.id.in_(watcher_ids),
            )
        )
    return query.where(
        or_(
            Request.initiator_id == uid,
            Request.assignee_id == uid,
            Request.head_id == uid,
            Request.id.in_(watcher_ids),
        )
    )


def apply_inbox_scope(db: Session, query, user: dict[str, Any], scope: InboxScope):
    uid = uuid.UUID(user["id"])
    role = user.get("role")

    if scope == "all":
        return apply_visibility_scope(query, user)
    if scope == "assigned":
        return query.where(
            Request.assignee_id == uid,
            Request.status.in_(["assigned", "in_progress", "revision"]),
        )
    if scope == "department":
        if not user.get("department_id"):
            return query.where(false())
        dept = uuid.UUID(user["department_id"])
        return query.where(
            Request.assignment_scope == "department",
            Request.target_department_id == dept,
            Request.status.notin_(["closed", "rejected", "draft"]),
        )
    if scope in {"to-accept", "to-review"}:
        status = "submitted" if scope == "to-accept" else "review"
        query = query.where(Request.status == status)
        if role != "admin" and user.get("department_id"):
            dept = uuid.UUID(user["department_id"])
            if is_head_of_department(db, uid, dept) or role == "head":
                return query.where(Request.target_department_id == dept)
            return query.where(false())
        return query
    if scope == "my-requests":
        return query.where(Request.initiator_id == uid)
    if scope == "overdue":
        return query.where(Request.overdue.is_(True), Request.status.notin_(["closed", "rejected"]))
    if scope == "escalated":
        return query.where(Request.escalated.is_(True), Request.status.notin_(["closed", "rejected"]))
    raise HTTPException(status_code=422, detail="Неизвестная категория выгрузки")


def _format_dt(value: datetime | None) -> str:
    if not value:
        return ""
    local = value.astimezone(_local_tz()) if value.tzinfo else value.replace(tzinfo=timezone.utc).astimezone(_local_tz())
    return local.strftime("%d.%m.%Y %H:%M")


def _yes_no(value: bool) -> str:
    return "Да" if value else "Нет"


def _safe_cell(value: object) -> object:
    if isinstance(value, str) and value.startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + value
    return value


def _form_fields_text(req: Request) -> str:
    data = req.form_data_json or {}
    schema = req.form_schema_snapshot_json or {}
    if not data:
        return ""
    labels: dict[str, str] = {}
    fields = schema.get("fields") if isinstance(schema, dict) else None
    if isinstance(fields, list):
        for field in fields:
            if isinstance(field, dict) and field.get("key"):
                labels[str(field["key"])] = str(field.get("label") or field["key"])
    parts = []
    for key, value in data.items():
        label = labels.get(str(key), str(key))
        if isinstance(value, (dict, list)):
            rendered = json.dumps(value, ensure_ascii=False)
        else:
            rendered = "" if value is None else str(value)
        parts.append(f"{label}: {rendered}")
    return "; ".join(parts)


def _request_row(
    req: Request,
    *,
    types: dict[uuid.UUID, RequestType],
    departments: dict[uuid.UUID, Department],
    users: dict[uuid.UUID, User],
    parents: dict[uuid.UUID, Request],
) -> list[object]:
    checklist = list(req.checklist or [])
    stages = list(req.stages or [])
    parent = parents.get(req.parent_request_id) if req.parent_request_id else None
    linked = ""
    if req.linked_doc_title or req.linked_doc_id:
        linked = f"{req.linked_doc_title or ''} ({req.linked_doc_id or ''})".strip()

    return [
        req.number,
        req.title,
        req.description or "",
        STATUS_LABELS.get(req.status, req.status),
        PRIORITY_LABELS.get(req.priority, req.priority),
        types.get(req.type_id).name if types.get(req.type_id) else "",
        departments.get(req.target_department_id).name if departments.get(req.target_department_id) else "",
        SCOPE_LABELS.get(req.assignment_scope or "department", req.assignment_scope),
        users.get(req.initiator_id).display_name if users.get(req.initiator_id) else "",
        users.get(req.assignee_id).display_name if req.assignee_id and users.get(req.assignee_id) else "",
        users.get(req.head_id).display_name if req.head_id and users.get(req.head_id) else "",
        _format_dt(req.created_at),
        _format_dt(req.updated_at),
        _format_dt(req.due_at),
        _format_dt(req.sla_deadline_at),
        _format_dt(req.closed_at),
        _yes_no(bool(req.overdue)),
        _yes_no(bool(req.escalated)),
        _format_dt(req.first_responded_at),
        parent.number if parent else "",
        linked,
        f"{sum(1 for item in checklist if item.is_done)}/{len(checklist)}" if checklist else "0/0",
        len(req.comments or []),
        len(req.attachments or []),
        len(req.watchers or []),
        f"{sum(1 for stage in stages if stage.status == 'done')}/{len(stages)}" if stages else "0/0",
        _form_fields_text(req),
    ]


def query_export_requests(
    db: Session,
    user: dict[str, Any],
    *,
    scope: InboxScope = "all",
    date_mode: DateMode = "all",
    date_field: DateField = "created_at",
    day: date | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    status: str | None = None,
    department_id: uuid.UUID | None = None,
    priority: str | None = None,
    overdue_only: bool = False,
) -> list[Request]:
    start, end = resolve_export_range(
        date_mode=date_mode, day=day, from_date=from_date, to_date=to_date
    )
    field = getattr(Request, date_field)
    query = select(Request).options(
        selectinload(Request.checklist),
        selectinload(Request.comments),
        selectinload(Request.attachments),
        selectinload(Request.watchers),
        selectinload(Request.stages),
        joinedload(Request.request_type),
    ).order_by(Request.created_at.desc())

    query = apply_inbox_scope(db, query, user, scope)

    if start is not None and end is not None:
        query = query.where(field.is_not(None), field >= start, field < end)
    if status:
        query = query.where(Request.status == status)
    if department_id:
        query = query.where(Request.target_department_id == department_id)
    if priority:
        query = query.where(Request.priority == priority)
    if overdue_only:
        query = query.where(Request.overdue.is_(True))

    rows = list(db.scalars(query.limit(MAX_EXPORT_ROWS + 1)).unique().all())
    if len(rows) > MAX_EXPORT_ROWS:
        raise HTTPException(
            status_code=400,
            detail=f"Слишком много заявок для выгрузки (больше {MAX_EXPORT_ROWS}). Сузьте фильтр по датам",
        )
    return [row for row in rows if can_view_request(db, user, row)]


def build_requests_workbook(
    db: Session,
    requests: list[Request],
    *,
    meta: dict[str, Any] | None = None,
) -> bytes:
    types = {row.id: row for row in db.scalars(select(RequestType)).all()}
    departments = {row.id: row for row in db.scalars(select(Department)).all()}
    users = {row.id: row for row in db.scalars(select(User)).all()}
    parent_ids = {row.parent_request_id for row in requests if row.parent_request_id}
    parents = {
        row.id: row
        for row in db.scalars(select(Request).where(Request.id.in_(parent_ids))).all()
    } if parent_ids else {}

    wb = Workbook()
    ws = wb.active
    ws.title = "Заявки"

    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="1F4E79")
    for col, title in enumerate(EXPORT_HEADERS, start=1):
        cell = ws.cell(row=1, column=col, value=title)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = Alignment(vertical="center", wrap_text=True)

    for row_idx, req in enumerate(requests, start=2):
        values = _request_row(req, types=types, departments=departments, users=users, parents=parents)
        for col_idx, value in enumerate(values, start=1):
            ws.cell(row=row_idx, column=col_idx, value=_safe_cell(value))

    widths = [14, 36, 40, 14, 12, 22, 20, 12, 20, 20, 20, 16, 16, 16, 16, 16, 12, 12, 16, 16, 24, 16, 12, 12, 12, 16, 40]
    for idx, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(idx)].width = width
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(EXPORT_HEADERS))}{max(len(requests) + 1, 1)}"

    meta_ws = wb.create_sheet("Параметры выгрузки")
    meta_ws.append(["Параметр", "Значение"])
    meta_ws["A1"].font = Font(bold=True)
    meta_ws["B1"].font = Font(bold=True)
    info = {
        "Сформировано": _format_dt(datetime.now(timezone.utc)),
        "Количество заявок": len(requests),
        **(meta or {}),
    }
    for key, value in info.items():
        meta_ws.append([key, "" if value is None else str(value)])
    meta_ws.column_dimensions["A"].width = 28
    meta_ws.column_dimensions["B"].width = 48

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export_requests_xlsx(
    db: Session,
    user: dict[str, Any],
    *,
    scope: InboxScope = "all",
    date_mode: DateMode = "all",
    date_field: DateField = "created_at",
    day: date | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    status: str | None = None,
    department_id: uuid.UUID | None = None,
    priority: str | None = None,
    overdue_only: bool = False,
) -> bytes:
    rows = query_export_requests(
        db,
        user,
        scope=scope,
        date_mode=date_mode,
        date_field=date_field,
        day=day,
        from_date=from_date,
        to_date=to_date,
        status=status,
        department_id=department_id,
        priority=priority,
        overdue_only=overdue_only,
    )
    start, end = resolve_export_range(
        date_mode=date_mode, day=day, from_date=from_date, to_date=to_date
    )
    meta = {
        "Категория": scope,
        "Поле даты": DATE_FIELD_LABELS.get(date_field, date_field),
        "Режим даты": date_mode,
        "Период с": _format_dt(start) if start else "—",
        "Период по (не включая)": _format_dt(end) if end else "—",
        "Статус": STATUS_LABELS.get(status, status) if status else "Все",
        "Приоритет": PRIORITY_LABELS.get(priority, priority) if priority else "Все",
        "Только просроченные": _yes_no(overdue_only),
    }
    return build_requests_workbook(db, rows, meta=meta)
