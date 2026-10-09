"""Обогащение контекста ask-page живыми данными CRM из БД (с ACL)."""

from __future__ import annotations

import re
import uuid
from typing import Any

from fastapi import HTTPException
from sqlalchemy.orm import Session

from backend.access import require_request_access
from backend.models.orm import Request as RequestModel
from backend.users import get_user_by_id


def _as_uuid(value: Any) -> uuid.UUID | None:
    if value is None:
        return None
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        return None


def _person_name(brief: dict[str, Any] | None) -> str | None:
    if not isinstance(brief, dict):
        return None
    return (brief.get("short_name") or brief.get("display_name") or "").strip() or None


def _page_data(context: dict[str, Any]) -> dict[str, Any]:
    data = context.get("data")
    return data if isinstance(data, dict) else {}


def _infer_kind(context: dict[str, Any]) -> str | None:
    data = _page_data(context)
    kind = data.get("kind")
    if kind:
        return str(kind)
    hash_ = str(context.get("hash") or "")
    if hash_.startswith("#pr/"):
        return "pr"
    if hash_.startswith("#request/"):
        return "request"
    if hash_.startswith("#ncr/"):
        return "ncr"
    if hash_.startswith("#project/"):
        return "project"
    return None


def _id_from_hash(hash_: str, prefix: str) -> str | None:
    if not hash_.startswith(prefix):
        return None
    rest = hash_[len(prefix) :].split("?")[0].strip("/")
    return rest or None


def _pr_people(db: Session, pr: dict[str, Any]) -> dict[str, Any]:
    from backend.services import pr_payment_service as pps
    from backend.services.pr_service import _user_brief

    pr_id = _as_uuid(pr.get("id"))
    buyer_brief = None
    if pr_id:
        buyer_id = pps._pr_procurement_user_id(db, pr_id)
        if buyer_id:
            buyer_brief = _user_brief(get_user_by_id(db, buyer_id))

    approval = pr.get("approval") if isinstance(pr.get("approval"), dict) else {}
    tasks = approval.get("tasks") if isinstance(approval.get("tasks"), list) else []
    pending: list[dict[str, Any]] = []
    for task in tasks:
        if not isinstance(task, dict):
            continue
        if task.get("status") != "pending":
            continue
        pending.append(
            {
                "step_key": task.get("step_key"),
                "step": task.get("title") or task.get("step_key") or "шаг",
                "assignee": _person_name(task.get("assignee")) or "не назначен",
                "assignee_id": (task.get("assignee") or {}).get("id")
                if isinstance(task.get("assignee"), dict)
                else None,
            }
        )

    return {
        "initiator": pr.get("creator"),
        "initiator_name": _person_name(pr.get("creator")) or "—",
        "direct_manager": pr.get("direct_manager"),
        "direct_manager_name": _person_name(pr.get("direct_manager")) or "—",
        "buyer": buyer_brief,
        "buyer_name": _person_name(buyer_brief) or "не назначен",
        "approval_pending": pending,
    }


def _enrich_pr(db: Session, user: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    from backend.services import pr_payment_service as pps
    from backend.services import pr_service as prs

    data = _page_data(context)
    pr_blob = data.get("pr") if isinstance(data.get("pr"), dict) else {}
    pr_id = _as_uuid(pr_blob.get("id")) or _as_uuid(_id_from_hash(str(context.get("hash") or ""), "#pr/"))
    if not pr_id:
        return context

    out = dict(context)
    out_data = dict(data)
    out_data["kind"] = "pr"
    try:
        pr = prs.get_pr(db, user, pr_id)
    except HTTPException as exc:
        out_data["db_enriched"] = False
        out_data["db_access_denied"] = str(exc.detail)
        out["data"] = out_data
        return out

    people = _pr_people(db, pr)
    payments_summary = None
    logistics_lines: list[dict[str, Any]] = []
    try:
        pay = pps.payments_view(db, user, pr_id)
        payments_summary = pay.get("summary")
        for line in pay.get("logistics_lines") or []:
            if not isinstance(line, dict):
                continue
            logi = line.get("logistics") if isinstance(line.get("logistics"), dict) else {}
            assignee = logi.get("assignee") if isinstance(logi.get("assignee"), dict) else None
            logistics_lines.append(
                {
                    "item_name": line.get("item_name"),
                    "logistics_status": logi.get("status") or line.get("logistics_status"),
                    "logistics_status_label": logi.get("status_label") or logi.get("label"),
                    "assignee_name": _person_name(assignee) or logi.get("assignee_name") or "—",
                }
            )
    except HTTPException:
        pass

    # phase for digests
    phase = pr_blob.get("phase") or data.get("phase")
    phase_label = pr_blob.get("phase_label") or data.get("phase_label")
    if not phase:
        status = pr.get("status")
        if status in {"draft", "in_approval", "revision", "rejected"}:
            phase, phase_label = "approval", "Согласование"
        elif status == "approved":
            phase, phase_label = "payment", "Оплата / договор"
        elif status == "closed":
            phase, phase_label = "closed", "Закрыт"

    pr_view = {
        **pr,
        "phase": phase,
        "phase_label": phase_label,
    }
    out_data.update(
        {
            "pr": pr_view,
            "people": people,
            "payments_summary": payments_summary,
            "logistics_lines": logistics_lines[:40],
            "db_enriched": True,
            "db_access_denied": None,
        }
    )
    out["data"] = out_data
    return out


def _enrich_request(db: Session, user: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    from sqlalchemy import select

    from backend.services import request_service as rs

    data = _page_data(context)
    req_blob = data.get("request") if isinstance(data.get("request"), dict) else {}
    ref = (
        req_blob.get("number")
        or req_blob.get("id")
        or _id_from_hash(str(context.get("hash") or ""), "#request/")
    )
    if not ref:
        return context

    out = dict(context)
    out_data = dict(data)
    out_data["kind"] = "request"
    req = db.scalar(select(RequestModel).where(RequestModel.number == str(ref)))
    if not req:
        uid = _as_uuid(ref)
        req = db.get(RequestModel, uid) if uid else None
    if not req:
        out_data["db_enriched"] = False
        out_data["db_access_denied"] = "Заявка не найдена"
        out["data"] = out_data
        return out
    try:
        require_request_access(db, user, req)
        doc = rs.request_to_dict(db, req, user=user)
    except HTTPException as exc:
        out_data["db_enriched"] = False
        out_data["db_access_denied"] = str(exc.detail)
        out["data"] = out_data
        return out

    out_data.update(
        {
            "request": doc,
            "people": {
                "initiator_name": doc.get("initiator_name") or "—",
                "assignee_name": doc.get("assignee_name") or "не назначен",
                "head_name": doc.get("head_name") or "—",
                "department_name": doc.get("target_department_name") or "—",
            },
            "db_enriched": True,
            "db_access_denied": None,
        }
    )
    out["data"] = out_data
    return out


def _enrich_ncr(db: Session, user: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    from backend.services import ncr_service as ncrs

    data = _page_data(context)
    ncr_blob = data.get("ncr") if isinstance(data.get("ncr"), dict) else {}
    ncr_id = _as_uuid(ncr_blob.get("id")) or _as_uuid(_id_from_hash(str(context.get("hash") or ""), "#ncr/"))
    if not ncr_id:
        return context

    out = dict(context)
    out_data = dict(data)
    out_data["kind"] = "ncr"
    try:
        doc = ncrs.get_ncr(db, user, ncr_id)
    except HTTPException as exc:
        out_data["db_enriched"] = False
        out_data["db_access_denied"] = str(exc.detail)
        out["data"] = out_data
        return out

    out_data.update(
        {
            "ncr": doc,
            "people": {
                "creator_name": _person_name(doc.get("creator")) or "—",
                "tech_assignee_name": _person_name(doc.get("tech_assignee")) or "не назначен",
                "closer_name": _person_name(doc.get("closer")) or "—",
            },
            "db_enriched": True,
            "db_access_denied": None,
        }
    )
    out["data"] = out_data
    return out


def _enrich_project(db: Session, user: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    from backend.services import project_service as projs

    data = _page_data(context)
    proj_blob = data.get("project") if isinstance(data.get("project"), dict) else {}
    project_id = _as_uuid(proj_blob.get("id")) or _as_uuid(
        _id_from_hash(str(context.get("hash") or ""), "#project/")
    )
    if not project_id:
        return context

    out = dict(context)
    out_data = dict(data)
    out_data["kind"] = "project"
    try:
        doc = projs.get_project_detail(db, user, project_id)
    except HTTPException as exc:
        out_data["db_enriched"] = False
        out_data["db_access_denied"] = str(exc.detail)
        out["data"] = out_data
        return out

    task_assignees: list[str] = []
    try:
        tasks = projs.list_tasks(db, user, project_id)
    except HTTPException:
        tasks = []
    for t in (tasks or [])[:30]:
        if not isinstance(t, dict):
            continue
        name = _person_name(t.get("assignee"))
        if name and name not in task_assignees:
            task_assignees.append(name)

    out_data.update(
        {
            "project": doc,
            "people": {
                "owner_name": _person_name(doc.get("owner_user")) or "—",
                "owner_department": (doc.get("owner_department") or {}).get("name")
                if isinstance(doc.get("owner_department"), dict)
                else "—",
                "task_assignees": task_assignees[:15],
            },
            "db_enriched": True,
            "db_access_denied": None,
        }
    )
    out["data"] = out_data
    return out


def enrich_page_context(db: Session, user: dict[str, Any], context: dict[str, Any] | None) -> dict[str, Any]:
    """Дочитать сущность из БД по kind/hash. Без сущности — вернуть контекст как есть."""
    raw = context if isinstance(context, dict) else {}
    kind = _infer_kind(raw)
    if kind == "pr":
        return _enrich_pr(db, user, raw)
    if kind == "request":
        return _enrich_request(db, user, raw)
    if kind == "ncr":
        return _enrich_ncr(db, user, raw)
    if kind == "project":
        return _enrich_project(db, user, raw)
    return raw


_REQ_REF_RE = re.compile(r"(?i)\b(WT-\d{4}-\d+)\b")


def _extract_pr_number(question: str) -> str | None:
    """Достать цифры номера из вопроса (P-00013 → 00013)."""
    q = question or ""
    m = re.search(r"(?i)\bP-(\d{4,6})\b", q)
    if m:
        return m.group(1)
    m = re.search(r"(?i)\bPR[\s\-_]*P?-?(\d{4,6})\b", q)
    if m:
        return m.group(1)
    return None


def _find_pr_row(db: Session, raw_num: str):
    from sqlalchemy import or_, select

    from backend.models.orm import PurchaseRequisition

    digits = (raw_num or "").strip()
    if not digits:
        return None
    bare = digits.lstrip("0") or "0"
    candidates = {
        digits,
        digits.zfill(5),
        bare.zfill(5),
        f"2026-{bare.zfill(4)}",
        f"2025-{bare.zfill(4)}",
    }
    row = db.scalar(select(PurchaseRequisition).where(PurchaseRequisition.number.in_(list(candidates))))
    if row:
        return row
    suffix = bare.zfill(4)
    rows = list(
        db.scalars(
            select(PurchaseRequisition).where(
                or_(
                    PurchaseRequisition.number.like(f"%-{suffix}"),
                    PurchaseRequisition.number == bare.zfill(5),
                )
            )
        ).all()
    )
    if len(rows) == 1:
        return rows[0]
    for r in rows:
        if r.number.endswith(suffix) or r.number.endswith(f"-{suffix}"):
            return r
    return None


def resolve_question_entity(
    db: Session, user: dict[str, Any], question: str, context: dict[str, Any] | None
) -> dict[str, Any]:
    """Если в вопросе указан PR/заявка не с текущего экрана — подгрузить из БД."""
    raw = context if isinstance(context, dict) else {}
    data = _page_data(raw)
    pr_num = _extract_pr_number(question)
    if pr_num:
        row = _find_pr_row(db, pr_num)
        if row:
            cur = data.get("pr") if isinstance(data.get("pr"), dict) else {}
            if str(cur.get("id") or "") == str(row.id):
                return raw
            fake = {
                **raw,
                "hash": f"#pr/{row.id}",
                "data": {**data, "kind": "pr", "pr": {"id": str(row.id)}},
            }
            return _enrich_pr(db, user, fake)

    req_m = _REQ_REF_RE.search(question or "")
    if req_m:
        number = req_m.group(1)
        cur = data.get("request") if isinstance(data.get("request"), dict) else {}
        if str(cur.get("number") or "") == number:
            return raw
        fake = {
            **raw,
            "hash": f"#request/{number}",
            "data": {**data, "kind": "request", "request": {"number": number}},
        }
        return _enrich_request(db, user, fake)

    return raw


def local_entity_summary(question: str, context: dict[str, Any]) -> str | None:
    """Краткая сводка по подгруженной из вопроса сущности."""
    data = _page_data(context)
    if data.get("db_access_denied"):
        return f"Нет доступа к данным: {data['db_access_denied']}."
    if not data.get("db_enriched"):
        return None
    if data.get("kind") == "pr":
        pr = data.get("pr") if isinstance(data.get("pr"), dict) else {}
        people = data.get("people") if isinstance(data.get("people"), dict) else {}
        number = pr.get("display_number") or pr.get("number") or "—"
        status = pr.get("status") or "—"
        phase = pr.get("phase_label") or pr.get("phase") or "—"
        lines = pr.get("lines") if isinstance(pr.get("lines"), list) else []
        creator = people.get("initiator_name") or "—"
        buyer = people.get("buyer_name") or "не назначен"
        parts = [
            f"PR {number}: статус «{status}», этап «{phase}».",
            f"Инициатор: {creator}. Закупщик: {buyer}.",
            f"Позиций: {len(lines)}.",
        ]
        q = (question or "").lower()
        if any(w in q for w in ("позиц", "что в", "состав", "товар", "закуп", "как")):
            for ln in lines[:8]:
                if isinstance(ln, dict):
                    parts.append(
                        f"- {ln.get('item_name') or '—'} × {ln.get('quantity') or '?'} {ln.get('unit') or ''}"
                    )
        return "\n".join(parts)

    if data.get("kind") == "request":
        req = data.get("request") if isinstance(data.get("request"), dict) else {}
        people = data.get("people") if isinstance(data.get("people"), dict) else {}
        number = req.get("number") or "—"
        return (
            f"Заявка {number}: статус «{req.get('status') or '—'}», "
            f"инициатор {people.get('initiator_name') or '—'}, "
            f"исполнитель {people.get('assignee_name') or 'не назначен'}."
        )
    return None


_WHO_BUYER = re.compile(
    r"закупщик|buyer|procurement|ответственн\w*\s+закуп|кто\s+вед[её]т\s+закуп",
    re.I,
)
_WHO_INIT = re.compile(r"инициатор|создател|автор|кто\s+создал|кто\s+подал", re.I)
_WHO_LOG = re.compile(r"логистик|в\s+пути|кто\s+на\s+логист", re.I)
_WHO_ASSIGN = re.compile(r"исполнител|assignee|кому\s+назначен|кто\s+делает", re.I)
_WHO_OWNER = re.compile(r"владел|owner|менеджер\s+проект|руководитель\s+проект", re.I)
_WHO_TECH = re.compile(r"технолог|tech_assignee|кто\s+на\s+тех", re.I)


def local_people_answer(question: str, context: dict[str, Any]) -> str | None:
    """Быстрые ответы «кто …» по блоку people / сущности из БД."""
    data = _page_data(context)
    if data.get("db_access_denied"):
        return f"Нет доступа к данным: {data['db_access_denied']}."
    kind = data.get("kind")
    people = data.get("people") if isinstance(data.get("people"), dict) else {}
    q = question or ""

    if kind == "pr":
        pr = data.get("pr") if isinstance(data.get("pr"), dict) else {}
        number = pr.get("display_number") or pr.get("number") or "—"
        if _WHO_BUYER.search(q) or (
            re.search(r"\bкто\b", q, re.I) and re.search(r"ответственн|закуп", q, re.I)
        ):
            buyer = people.get("buyer_name") or "не назначен"
            return f"Закупщик по PR {number}: {buyer}."
        if _WHO_INIT.search(q):
            return f"Инициатор PR {number}: {people.get('initiator_name') or '—'}."
        if _WHO_LOG.search(q):
            lines = data.get("logistics_lines") if isinstance(data.get("logistics_lines"), list) else []
            if not lines:
                return f"По PR {number} позиций в логистике пока нет (или нет данных)."
            bits = [
                f"{(l.get('item_name') or 'позиция')[:40]} → {l.get('assignee_name') or '—'} "
                f"({l.get('logistics_status_label') or l.get('logistics_status') or '—'})"
                for l in lines[:8]
                if isinstance(l, dict)
            ]
            return f"Логистика по PR {number}: " + "; ".join(bits) + ("…" if len(lines) > 8 else ".")
        if re.search(r"согласован|на\s+ком\s+сейчас|чей\s+шаг|кто\s+должен", q, re.I):
            pending = people.get("approval_pending") or []
            if not pending:
                return f"По PR {number} активных шагов согласования нет (или согласование завершено)."
            bits = [f"{p.get('step')}: {p.get('assignee')}" for p in pending if isinstance(p, dict)]
            return f"Сейчас по PR {number} ждут: " + "; ".join(bits) + "."

    if kind == "request":
        req = data.get("request") if isinstance(data.get("request"), dict) else {}
        number = req.get("number") or "—"
        if _WHO_INIT.search(q):
            return f"Инициатор заявки {number}: {people.get('initiator_name') or '—'}."
        if _WHO_ASSIGN.search(q) or (
            re.search(r"\bкто\b", q, re.I) and re.search(r"делает|назначен|исполн|ответствен", q, re.I)
        ):
            return f"Исполнитель заявки {number}: {people.get('assignee_name') or 'не назначен'}."

    if kind == "ncr":
        ncr = data.get("ncr") if isinstance(data.get("ncr"), dict) else {}
        number = ncr.get("display_number") or ncr.get("number") or "—"
        if _WHO_INIT.search(q):
            return f"Создатель NCR {number}: {people.get('creator_name') or '—'}."
        if _WHO_TECH.search(q) or _WHO_ASSIGN.search(q):
            return f"Технолог по NCR {number}: {people.get('tech_assignee_name') or 'не назначен'}."

    if kind == "project":
        proj = data.get("project") if isinstance(data.get("project"), dict) else {}
        name = proj.get("name") or "—"
        if _WHO_OWNER.search(q) or (
            re.search(r"\bкто\b", q, re.I) and re.search(r"владел|менеджер|ведет\s+проект", q, re.I)
        ):
            return f"Владелец проекта «{name}»: {people.get('owner_name') or '—'}."

    return None
