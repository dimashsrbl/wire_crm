"""Виртуальный Димаш — ChatGPT-подобный чат CRM → WireTech AI Platform."""

from __future__ import annotations

import json
import re
import shutil
import tempfile
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response
from sqlalchemy.orm import Session

from backend.audit import log_audit
from backend.auth import require_user
from backend.config import get_settings
from backend.db import get_db
from backend.integration.ai_client import AiPlatformClient
from backend.schemas.api import DimashAskCrm, DimashAskPage, DimashCadGenerate, DimashChatCreate
from backend.upload_security import save_validated_upload

router = APIRouter(prefix="/api/dimash", tags=["dimash"])

MAX_DIMASH_FILES = 10
ASK_PAGE_CONTEXT_CHARS = 80_000
ASK_PAGE_DIGEST_CHARS = 12_000

from backend.integration.dimash_modes import looks_like_crm_question as _looks_like_crm_question

_PAGE_ONLY_MISS_RE = re.compile(
    r"(?i)(в\s+переданных\s+данных\s+нет|нет\s+информации\s+о|"
    r"не\s+хватает\s+данных|не\s+вижу\s+(?:такой|этого)|"
    r"не\s+найдено\s+в\s+(?:контексте|данных\s+экрана))"
)


def _answer_misses_page_facts(answer: str) -> bool:
    return bool(_PAGE_ONLY_MISS_RE.search(answer or ""))


def _client() -> AiPlatformClient:
    return AiPlatformClient()


def _truncate_context(context: dict[str, Any] | None) -> dict[str, Any]:
    """Обрезать большой JSON, сохраняя kind/page_title/hash для дайджеста."""
    raw = context if isinstance(context, dict) else {"value": context}
    try:
        blob = json.dumps(raw, ensure_ascii=False, default=str)
    except TypeError:
        blob = str(raw)
    if len(blob) <= ASK_PAGE_CONTEXT_CHARS:
        return raw

    # Сохраняем метаданные и data.kind — иначе ask-page теряет тип экрана
    kept: dict[str, Any] = {
        "_truncated": True,
        "note": f"Контекст обрезан до {ASK_PAGE_CONTEXT_CHARS} символов",
    }
    for key in ("page_title", "hash", "page", "title"):
        if key in raw:
            kept[key] = raw[key]
    data = raw.get("data")
    if isinstance(data, dict):
        slim_data: dict[str, Any] = {}
        if data.get("kind"):
            slim_data["kind"] = data["kind"]
        try:
            data_blob = json.dumps(data, ensure_ascii=False, default=str)
        except TypeError:
            data_blob = str(data)
        budget = max(2000, ASK_PAGE_CONTEXT_CHARS - 2000)
        if len(data_blob) <= budget:
            slim_data.update(data)
        else:
            slim_data["_preview"] = data_blob[:budget]
            # ключевые поля для дайджеста
            for k in ("summary", "board_counts", "section", "total", "employees", "items"):
                if k in data:
                    slim_data[k] = data[k]
        kept["data"] = slim_data
    else:
        kept["preview"] = blob[:ASK_PAGE_CONTEXT_CHARS]
    return kept


def _page_data(context: dict[str, Any]) -> dict[str, Any]:
    data = context.get("data")
    return data if isinstance(data, dict) else context if isinstance(context, dict) else {}


def _kpi_rows(data: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for emp in data.get("employees") or []:
        if not isinstance(emp, dict):
            continue
        stats = emp.get("stats") if isinstance(emp.get("stats"), dict) else {}
        rows.append(
            {
                "name": emp.get("display_name") or emp.get("name") or "—",
                "department": emp.get("department_name") or "",
                "active": int(stats.get("active") or 0),
                "overdue": int(stats.get("overdue_active") or stats.get("overdue") or 0),
                "completed": int(stats.get("completed") or 0),
                "completed_period": int(stats.get("completed_period") or 0),
            }
        )
    rows.sort(key=lambda r: (-r["active"], -r["overdue"], r["name"]))
    return rows


def _build_page_digest(context: dict[str, Any]) -> str:
    """Короткий текстовый дайджест страницы — главный источник правды."""
    page = context.get("page_title") or context.get("hash") or ""
    data = _page_data(context)
    kind = data.get("kind") or "unknown"
    lines = [f"Страница WireFlow: {page}", f"Тип данных: {kind}"]

    if kind == "kpi":
        summary = data.get("summary") or {}
        lines.append(
            "Сводка KPI: "
            f"сотрудников={summary.get('employees_count', '—')}, "
            f"активных={summary.get('total_active', '—')}, "
            f"выполнено={summary.get('total_completed', '—')}, "
            f"просрочено={summary.get('total_overdue', '—')}"
        )
        lines.append("Рейтинг сотрудников по активным задачам (убыв.):")
        for i, row in enumerate(_kpi_rows(data)[:20], 1):
            lines.append(
                f"{i}. {row['name']} ({row['department']}): "
                f"активных={row['active']}, просрочено={row['overdue']}, "
                f"выполнено={row['completed']}"
            )
        top = _kpi_rows(data)[:1]
        if top:
            lines.append(
                f"ИТОГ: больше всего активных задач у {top[0]['name']} — {top[0]['active']}."
            )
    elif kind == "inbox":
        counts = data.get("board_counts") or {}
        pr = counts.get("pr") or {}
        lines.append(
            "Канбан PR: "
            f"согласование={pr.get('approval', 0)}, "
            f"оплата/договор={pr.get('payment', 0)}, "
            f"логистика={pr.get('logistics', 0)}, "
            f"закрыты={pr.get('closed', 0)}"
        )
        if counts.get("hint"):
            lines.append(str(counts["hint"]))
        for item in (data.get("items") or [])[:40]:
            if not isinstance(item, dict):
                continue
            lines.append(
                f"- [{item.get('kind')}] {item.get('number')}: "
                f"status={item.get('status_label') or item.get('status')}, "
                f"kanban={item.get('kanban_label') or item.get('phase_label') or item.get('kanban_column')}"
            )
    elif kind == "dashboard":
        summary = data.get("summary") or {}
        lines.append(f"Статистика: {json.dumps(summary, ensure_ascii=False, default=str)}")
        lines.append(
            "По отделам: "
            + json.dumps(data.get("by_department") or [], ensure_ascii=False, default=str)[:2000]
        )
    elif kind == "reports":
        summary = data.get("summary") or {}
        section = data.get("section") or "departments"
        lines.append(f"Секция отчёта: {section}")
        lines.append(
            "Сводка: "
            f"создано={summary.get('created', '—')}, "
            f"закрыто={summary.get('closed', '—')}, "
            f"просрочено={summary.get('overdue', '—')}, "
            f"эскалации={summary.get('escalated', '—')}"
        )
        rows_key = {
            "types": "sla_by_type",
            "workload": "workload",
            "departments": "sla_by_department",
        }.get(section, "sla_by_department")
        rows = data.get(rows_key) or data.get("sla_by_department") or []
        lines.append("Строки отчёта (name / total / overdue / escalated):")
        ranked = sorted(
            [r for r in rows if isinstance(r, dict)],
            key=lambda r: -int(r.get("total") or 0),
        )
        for i, row in enumerate(ranked[:20], 1):
            lines.append(
                f"{i}. {row.get('name') or '—'}: всего={row.get('total', 0)}, "
                f"закрыто={row.get('closed', 0)}, просрочено={row.get('overdue', 0)}, "
                f"эскалации={row.get('escalated', 0)}"
            )
        if ranked:
            lines.append(
                f"ИТОГ: больше всего задач у «{ranked[0].get('name')}» — {ranked[0].get('total', 0)}."
            )
    elif kind == "archive":
        items = [i for i in (data.get("items") or []) if isinstance(i, dict)]
        total = int(data.get("total") if data.get("total") is not None else len(items))
        overdue = sum(1 for i in items if i.get("overdue") or i.get("is_overdue"))
        lines.append(f"Всего заявок в архиве (на экране/фильтре): {total}")
        lines.append(f"Просроченных в списке: {overdue}")
        lines.append("Список заявок:")
        for i in items[:50]:
            assignee = (
                i.get("assignee")
                or i.get("assignee_name")
                or i.get("executor_name")
                or "не назначен"
            )
            overdue_flag = "да" if (i.get("overdue") or i.get("is_overdue")) else "нет"
            lines.append(
                f"- {i.get('number') or '—'}: «{(i.get('title') or '')[:80]}», "
                f"статус={_status_ru(i.get('status'))}, "
                f"исполнитель={assignee}, просрочена={overdue_flag}"
            )
        current = data.get("current")
        if isinstance(current, dict):
            req = current.get("request") if isinstance(current.get("request"), dict) else current
            lines.append(
                "Открыта карточка: "
                f"{req.get('number') or '—'} «{(req.get('title') or '')[:80]}», "
                f"статус={_status_ru(req.get('status'))}, "
                f"исполнитель={req.get('assignee_name') or req.get('assignee') or '—'}"
            )
    elif kind == "pr":
        pr = data.get("pr") if isinstance(data.get("pr"), dict) else {}
        people = data.get("people") if isinstance(data.get("people"), dict) else {}
        lines.append(f"PR: {pr.get('display_number') or pr.get('number') or '—'}")
        lines.append(f"Статус: {_status_ru(pr.get('status'))}")
        if pr.get("phase_label") or pr.get("phase"):
            lines.append(f"Этап: {pr.get('phase_label') or pr.get('phase')}")
        if pr.get("cost_code"):
            lines.append(
                f"Cost Code: {pr.get('cost_code')}"
                + (f" ({pr.get('cost_code_title')})" if pr.get("cost_code_title") else "")
            )
        if pr.get("request_no"):
            lines.append(f"№ запроса: {pr.get('request_no')}")
        if pr.get("urgency_label") or pr.get("urgency_days"):
            lines.append(f"Срочность: {pr.get('urgency_label') or pr.get('urgency_days')}")
        if pr.get("request_reason"):
            lines.append(f"Обоснование: {str(pr.get('request_reason'))[:500]}")
        lines.append("=== ЛЮДИ ===")
        lines.append(f"Инициатор: {people.get('initiator_name') or _person_from_brief(pr.get('creator'))}")
        lines.append(
            f"Закупщик (ответственный закуп): "
            f"{people.get('buyer_name') or 'не назначен'}"
        )
        lines.append(
            f"Непосредственный руководитель: "
            f"{people.get('direct_manager_name') or _person_from_brief(pr.get('direct_manager'))}"
        )
        pending = people.get("approval_pending") or []
        if pending:
            lines.append("Ожидают согласования:")
            for p in pending[:10]:
                if isinstance(p, dict):
                    lines.append(f"- {p.get('step')}: {p.get('assignee')}")
        pay_sum = data.get("payments_summary") if isinstance(data.get("payments_summary"), dict) else None
        if pay_sum:
            lines.append(
                "Платежи по позициям: "
                f"всего={pay_sum.get('total', 0)}, открыто={pay_sum.get('open', 0)}, "
                f"отправлено={pay_sum.get('sent', 0)}, оплачено={pay_sum.get('paid', 0)}"
            )
        logi = data.get("logistics_lines") if isinstance(data.get("logistics_lines"), list) else []
        if logi:
            lines.append("Логистика (позиции):")
            for l in logi[:15]:
                if not isinstance(l, dict):
                    continue
                lines.append(
                    f"- {(l.get('item_name') or 'поз')[:60]}: "
                    f"{l.get('assignee_name') or '—'} / "
                    f"{l.get('logistics_status_label') or l.get('logistics_status') or '—'}"
                )
        pr_lines = pr.get("lines") if isinstance(pr.get("lines"), list) else []
        if pr_lines:
            lines.append(f"Позиций в PR: {len(pr_lines)}")
            for ln in pr_lines[:12]:
                if isinstance(ln, dict):
                    lines.append(
                        f"- {ln.get('item_name') or '—'} × {ln.get('quantity') or '?'} {ln.get('unit') or ''}"
                    )
        if data.get("db_access_denied"):
            lines.append(f"ВНИМАНИЕ: {data.get('db_access_denied')}")
    elif kind == "request":
        req = data.get("request") if isinstance(data.get("request"), dict) else {}
        people = data.get("people") if isinstance(data.get("people"), dict) else {}
        lines.append(f"Заявка: {req.get('number') or '—'}")
        lines.append(f"Тема: {(req.get('title') or '')[:200]}")
        lines.append(f"Статус: {_status_ru(req.get('status'))}")
        lines.append(f"Тип: {req.get('type_name') or '—'}")
        lines.append(f"Отдел: {people.get('department_name') or req.get('target_department_name') or '—'}")
        lines.append("=== ЛЮДИ ===")
        lines.append(f"Инициатор: {people.get('initiator_name') or req.get('initiator_name') or '—'}")
        lines.append(f"Исполнитель: {people.get('assignee_name') or req.get('assignee_name') or 'не назначен'}")
        lines.append(f"Руководитель отдела: {people.get('head_name') or req.get('head_name') or '—'}")
        if req.get("due_at"):
            lines.append(f"Срок: {req.get('due_at')}")
        if req.get("overdue"):
            lines.append("Просрочена: да")
        if data.get("db_access_denied"):
            lines.append(f"ВНИМАНИЕ: {data.get('db_access_denied')}")
    elif kind == "ncr":
        ncr = data.get("ncr") if isinstance(data.get("ncr"), dict) else {}
        people = data.get("people") if isinstance(data.get("people"), dict) else {}
        lines.append(f"NCR: {ncr.get('display_number') or ncr.get('number') or '—'}")
        lines.append(f"Статус: {ncr.get('status_label') or ncr.get('status') or '—'}")
        lines.append(f"Изделие: {(ncr.get('product_name') or '')[:120]}")
        lines.append("=== ЛЮДИ ===")
        lines.append(f"Создатель: {people.get('creator_name') or '—'}")
        lines.append(f"Технолог: {people.get('tech_assignee_name') or 'не назначен'}")
        lines.append(f"Закрывающий: {people.get('closer_name') or '—'}")
        if data.get("db_access_denied"):
            lines.append(f"ВНИМАНИЕ: {data.get('db_access_denied')}")
    elif kind == "project":
        proj = data.get("project") if isinstance(data.get("project"), dict) else {}
        people = data.get("people") if isinstance(data.get("people"), dict) else {}
        lines.append(f"Проект: {proj.get('name') or '—'} ({proj.get('code') or '—'})")
        lines.append(f"Статус: {proj.get('status_label') or proj.get('status') or '—'}")
        lines.append("=== ЛЮДИ ===")
        lines.append(f"Владелец: {people.get('owner_name') or '—'}")
        lines.append(f"Отдел владельца: {people.get('owner_department') or '—'}")
        assignees = people.get("task_assignees") or []
        if assignees:
            lines.append("Исполнители задач: " + ", ".join(str(a) for a in assignees[:12]))
        if data.get("db_access_denied"):
            lines.append(f"ВНИМАНИЕ: {data.get('db_access_denied')}")
    else:
        blob = json.dumps(data, ensure_ascii=False, default=str)
        lines.append(blob[:6000])

    digest = "\n".join(lines)
    return digest[:ASK_PAGE_DIGEST_CHARS]


def _person_from_brief(brief: Any) -> str:
    if isinstance(brief, dict):
        return (brief.get("short_name") or brief.get("display_name") or "—") or "—"
    return "—"


def _report_rows(data: dict[str, Any]) -> list[dict[str, Any]]:
    section = data.get("section") or "departments"
    rows_key = {
        "types": "sla_by_type",
        "workload": "workload",
        "departments": "sla_by_department",
        "comparison": "sla_by_department",
    }.get(section, "sla_by_department")
    rows = data.get(rows_key) or data.get("sla_by_department") or []
    out: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        out.append(
            {
                "name": row.get("name") or "—",
                "total": int(row.get("total") or 0),
                "closed": int(row.get("closed") or 0),
                "overdue": int(row.get("overdue") or 0),
                "escalated": int(row.get("escalated") or 0),
            }
        )
    out.sort(key=lambda r: (-r["total"], -r["overdue"], r["name"]))
    return out


def _local_kpi_answer(question: str, context: dict[str, Any]) -> str | None:
    data = _page_data(context)
    if data.get("kind") != "kpi":
        return None
    q = (question or "").lower()
    rows = _kpi_rows(data)
    if not rows:
        return "На экране KPI сейчас нет сотрудников с данными."
    if any(w in q for w in ("больше всего актив", "больше актив", "лидер", "максимум актив", "у кого больше")):
        top = rows[0]
        dept = f" ({top['department']})" if top["department"] else ""
        rest = "; ".join(f"{r['name']} ({r['active']})" for r in rows[1:5] if r["active"])
        tail = f" Далее: {rest}." if rest else ""
        return f"Больше всего активных задач у {top['name']}{dept} — {top['active']}.{tail}"
    if any(w in q for w in ("просроч", "overdue")):
        ranked = sorted(rows, key=lambda r: (-r["overdue"], -r["active"], r["name"]))
        top = ranked[0]
        if top["overdue"] <= 0:
            return "Сейчас на экране KPI нет сотрудников с просроченными задачами."
        rest = "; ".join(f"{r['name']} ({r['overdue']})" for r in ranked[1:5] if r["overdue"])
        tail = f" Далее: {rest}." if rest else ""
        return f"Больше всего просроченных у {top['name']} — {top['overdue']}.{tail}"
    summary = data.get("summary") or {}
    return (
        f"На экране KPI: сотрудников {summary.get('employees_count', '—')}, "
        f"активных задач {summary.get('total_active', '—')}, "
        f"просрочено {summary.get('total_overdue', '—')}. "
        f"Лидер по активным: {rows[0]['name']} ({rows[0]['active']})."
    )


def _local_reports_answer(question: str, context: dict[str, Any]) -> str | None:
    data = _page_data(context)
    if data.get("kind") != "reports":
        return None
    q = (question or "").lower()
    summary = data.get("summary") or {}
    rows = _report_rows(data)
    if any(w in q for w in ("какого отдела", "какой отдел", "больше всего задач", "больше задач", "лидер")):
        if not rows:
            return "В отчёте за выбранный период нет строк по отделам/типам."
        top = rows[0]
        rest = "; ".join(f"{r['name']} ({r['total']})" for r in rows[1:5] if r["total"])
        tail = f" Далее: {rest}." if rest else ""
        label = "отдела" if (data.get("section") or "departments") == "departments" else "позиции"
        return f"Больше всего задач у {label} «{top['name']}» — {top['total']}.{tail}"
    if "просроч" in q and rows:
        ranked = sorted(rows, key=lambda r: (-r["overdue"], -r["total"], r["name"]))
        top = ranked[0]
        return f"Больше всего просроченных у «{top['name']}» — {top['overdue']} (всего задач {top['total']})."
    if "эскал" in q and rows:
        ranked = sorted(rows, key=lambda r: (-r["escalated"], -r["total"], r["name"]))
        top = ranked[0]
        return f"Больше всего эскалаций у «{top['name']}» — {top['escalated']}."
    parts = [
        f"По отчёту на экране: создано {summary.get('created', '—')}, "
        f"закрыто {summary.get('closed', '—')}, "
        f"просрочено {summary.get('overdue', '—')}, "
        f"эскалации {summary.get('escalated', '—')}."
    ]
    if rows:
        parts.append(
            "По строкам: "
            + "; ".join(f"{r['name']} — {r['total']}" for r in rows[:8])
            + "."
        )
        parts.append(f"Больше всего задач: «{rows[0]['name']}» ({rows[0]['total']}).")
    return " ".join(parts)


def _local_inbox_answer(question: str, context: dict[str, Any]) -> str | None:
    data = _page_data(context)
    if data.get("kind") != "inbox":
        return None
    q = (question or "").lower()
    counts = (data.get("board_counts") or {}).get("pr") or {}
    items = [i for i in (data.get("items") or []) if isinstance(i, dict)]
    prs = [i for i in items if i.get("kind") == "pr"]
    if any(w in q for w in ("оплат", "payment", "договор")):
        on_pay = [i for i in prs if i.get("kanban_column") == "payment" or i.get("phase") == "payment" or i.get("is_on_payment")]
        n = counts.get("payment")
        if n is None:
            n = len(on_pay)
        nums = ", ".join(str(i.get("number") or "") for i in on_pay[:8] if i.get("number"))
        return f"PR на этапе «Оплата / договор»: {n}." + (f" Сейчас: {nums}." if nums else "")
    if "сколько pr" in q or "сколько пr" in q or q.strip() in {"сколько pr", "сколько pr?"}:
        return (
            f"На дашборде PR: согласование {counts.get('approval', 0)}, "
            f"оплата/договор {counts.get('payment', 0)}, "
            f"логистика {counts.get('logistics', 0)}, "
            f"закрыты {counts.get('closed', 0)}."
        )
    return (
        f"На дашборде сейчас документов: {data.get('total', len(items))}. "
        f"PR — оплата/договор: {counts.get('payment', 0)}, "
        f"согласование: {counts.get('approval', 0)}, "
        f"логистика: {counts.get('logistics', 0)}."
    )


def _local_dashboard_answer(question: str, context: dict[str, Any]) -> str | None:
    data = _page_data(context)
    if data.get("kind") != "dashboard":
        return None
    summary = data.get("summary") or {}
    return (
        f"Статистика на экране: открытые {summary.get('open', '—')}, "
        f"закрытые {summary.get('closed', '—')}, "
        f"просрочки {summary.get('overdue', '—')}, "
        f"эскалации {summary.get('escalated', '—')}."
    )


def _status_ru(status: str | None) -> str:
    labels = {
        "draft": "черновик",
        "submitted": "подана",
        "accepted": "принята",
        "assigned": "назначена",
        "in_progress": "в работе",
        "review": "на проверке",
        "revision": "на доработке",
        "completed": "выполнена",
        "closed": "закрыта",
        "rejected": "отклонена",
        "approved": "утверждён",
        "in_approval": "на согласовании",
    }
    return labels.get(str(status or ""), str(status or "—"))


def _local_archive_answer(question: str, context: dict[str, Any]) -> str | None:
    data = _page_data(context)
    if data.get("kind") != "archive":
        return None
    q = (question or "").lower()
    items = [i for i in (data.get("items") or []) if isinstance(i, dict)]
    total = int(data.get("total") if data.get("total") is not None else len(items))
    overdue = sum(1 for i in items if i.get("overdue") or i.get("is_overdue"))
    by_status: dict[str, int] = {}
    for i in items:
        st = str(i.get("status") or "unknown")
        by_status[st] = by_status.get(st, 0) + 1

    if any(w in q for w in ("сколько", "количество", "всего")):
        extra = ""
        if overdue:
            extra = f" Из них просроченных в списке на экране: {overdue}."
        return f"В архиве сейчас {total} заявок.{extra}"

    if "просроч" in q:
        if not overdue:
            return "В текущем списке архива просроченных заявок нет."
        nums = ", ".join(
            str(i.get("number"))
            for i in items
            if (i.get("overdue") or i.get("is_overdue")) and i.get("number")
        )[:200]
        return f"Просроченных в списке на экране: {overdue}." + (f" Например: {nums}." if nums else "")

    if any(w in q for w in ("исполнител", "у кого", "назначен", "ответственн")):
        matches: list[str] = []
        for i in items:
            title = str(i.get("title") or "").lower()
            number = str(i.get("number") or "").lower()
            # если в вопросе есть номер/фрагмент названия — сужаем
            tokens = [t for t in re.findall(r"[a-zA-Zа-яА-Я0-9\-]{3,}", q) if t not in {
                "исполнител", "исполнитель", "заявки", "заявка", "кого", "кто", "какой", "какая"
            }]
            hit = True
            if tokens:
                blob = f"{number} {title}"
                hit = any(t in blob for t in tokens if t not in {"про", "для", "это"})
            if not hit:
                continue
            assignee = i.get("assignee") or i.get("assignee_name") or i.get("executor_name") or "не назначен"
            matches.append(f"{i.get('number') or '—'} — {assignee}")
        if len(matches) == 1:
            return f"Исполнитель: {matches[0]}."
        if matches:
            return "Исполнители: " + "; ".join(matches[:8]) + "."
        if items:
            sample = "; ".join(
                f"{i.get('number')} — {i.get('assignee') or i.get('assignee_name') or 'не назначен'}"
                for i in items[:8]
            )
            return f"По списку на экране: {sample}."

    current = data.get("current")
    if isinstance(current, dict) and any(w in q for w in ("этой", "выбран", "открыт", "текущ")):
        req = current.get("request") if isinstance(current.get("request"), dict) else current
        number = req.get("number") or "—"
        title = req.get("title") or ""
        status = _status_ru(req.get("status"))
        overdue_flag = " Да, просрочена." if (req.get("overdue") or req.get("is_overdue")) else ""
        return f"Открыта заявка {number}" + (f" «{title}»" if title else "") + f", статус: {status}.{overdue_flag}"

    status_bits = ", ".join(f"{_status_ru(k)} — {v}" for k, v in sorted(by_status.items(), key=lambda x: -x[1])[:6])
    parts = [f"В архиве {total} заявок."]
    if status_bits:
        parts.append(f"По статусам в списке: {status_bits}.")
    if overdue:
        parts.append(f"Просроченных в списке: {overdue}.")
    if items:
        sample = "; ".join(
            f"{i.get('number')} «{(i.get('title') or '')[:40]}» ({_status_ru(i.get('status'))})"
            for i in items[:5]
        )
        parts.append(f"Примеры: {sample}.")
    return " ".join(parts)


def _local_entity_answer(question: str, context: dict[str, Any]) -> str | None:
    from backend.services.dimash_context_service import local_people_answer

    people_ans = local_people_answer(question, context)
    if people_ans:
        return people_ans

    data = _page_data(context)
    kind = data.get("kind")
    if kind not in {"request", "pr", "ncr", "project"}:
        return None
    if data.get("db_access_denied"):
        return f"Нет доступа к данным: {data['db_access_denied']}."
    key = {"request": "request", "pr": "pr", "ncr": "ncr", "project": "project"}[kind]
    doc = data.get(key) if isinstance(data.get(key), dict) else None
    if not doc:
        return None
    q = (question or "").lower()
    if kind == "request":
        number = doc.get("number") or "—"
        title = doc.get("title") or ""
        status = _status_ru(doc.get("status"))
        people = data.get("people") if isinstance(data.get("people"), dict) else {}
        assignee = people.get("assignee_name") or doc.get("assignee_name") or "не назначен"
        initiator = people.get("initiator_name") or doc.get("initiator_name") or "—"
        overdue = " Просрочена." if doc.get("overdue") else ""
        if any(w in q for w in ("статус", "на каком", "где")):
            return f"Заявка {number} сейчас в статусе «{status}».{overdue}"
        if "исполнител" in q:
            return f"Исполнитель заявки {number}: {assignee}."
        return (
            f"Заявка {number}"
            + (f" «{title}»" if title else "")
            + f": статус «{status}», инициатор {initiator}, исполнитель {assignee}.{overdue}"
        )
    if kind == "pr":
        number = doc.get("display_number") or doc.get("number") or "—"
        status = _status_ru(doc.get("status"))
        phase = doc.get("phase_label") or doc.get("phase") or "—"
        people = data.get("people") if isinstance(data.get("people"), dict) else {}
        if any(w in q for w in ("статус", "этап", "на каком", "где")):
            return f"PR {number}: статус «{status}», этап «{phase}»."
        buyer = people.get("buyer_name")
        init = people.get("initiator_name")
        extra = ""
        if buyer:
            extra += f" Закупщик: {buyer}."
        if init:
            extra += f" Инициатор: {init}."
        return f"PR {number}: статус «{status}», этап «{phase}».{extra}"
    if kind == "ncr":
        number = doc.get("number") or doc.get("display_number") or "—"
        status = doc.get("status_label") or doc.get("status") or "—"
        people = data.get("people") if isinstance(data.get("people"), dict) else {}
        if any(w in q for w in ("статус", "на каком", "где")):
            return f"NCR {number}: статус «{status}»."
        tech = people.get("tech_assignee_name")
        return (
            f"NCR {number}: статус «{status}»"
            + (f", технолог {tech}" if tech else "")
            + "."
        )
    if kind == "project":
        name = doc.get("name") or "—"
        status = doc.get("status_label") or doc.get("status") or "—"
        people = data.get("people") if isinstance(data.get("people"), dict) else {}
        owner = people.get("owner_name")
        if any(w in q for w in ("статус", "на каком", "где")):
            return f"Проект «{name}»: статус «{status}»."
        return (
            f"Проект «{name}»: статус «{status}»"
            + (f", владелец {owner}" if owner else "")
            + "."
        )
    return None


def _local_planner_answer(question: str, context: dict[str, Any]) -> str | None:
    data = _page_data(context)
    if data.get("kind") != "planner":
        return None
    items = [i for i in (data.get("items") or []) if isinstance(i, dict)]
    total = len(items)
    if any(w in (question or "").lower() for w in ("сколько", "количество", "всего")):
        return f"В планировщике на экране {total} элементов."
    return f"В планировщике сейчас {total} элементов на экране."


def _human_summary_answer(context: dict[str, Any]) -> str:
    """Человеческий fallback — без JSON и служебных полей."""
    data = _page_data(context)
    kind = data.get("kind") or "unknown"
    title = context.get("page_title") or "экране"
    if kind == "archive":
        return _local_archive_answer("сводка", context) or f"Открыт раздел «{title}»."
    if kind == "kpi":
        return _local_kpi_answer("сводка", context) or f"Открыт раздел KPI."
    if kind == "reports":
        return _local_reports_answer("сводка", context) or f"Открыт раздел отчётов."
    if kind == "inbox":
        return _local_inbox_answer("сводка", context) or f"Открыт дашборд."
    if kind == "dashboard":
        return _local_dashboard_answer("сводка", context) or f"Открыта статистика."
    if kind in {"request", "pr", "ncr", "project"}:
        return _local_entity_answer("сводка", context) or f"Открыта карточка на странице «{title}»."
    if kind == "planner":
        return _local_planner_answer("сколько", context) or f"Открыт планировщик."
    return f"Открыт раздел «{title}». Задайте конкретнее: сколько, кто, какой статус, что просрочено."


def _local_page_answer(question: str, context: dict[str, Any]) -> str | None:
    """Ответ только из данных экрана CRM — без AI ask (там BOM/RAG)."""
    kind = _page_data(context).get("kind")
    if kind == "kpi":
        return _local_kpi_answer(question, context)
    if kind == "reports":
        return _local_reports_answer(question, context)
    if kind == "inbox":
        return _local_inbox_answer(question, context)
    if kind == "dashboard":
        return _local_dashboard_answer(question, context)
    if kind == "archive":
        return _local_archive_answer(question, context)
    if kind in {"request", "pr", "ncr", "project"}:
        return _local_entity_answer(question, context)
    if kind == "planner":
        return _local_planner_answer(question, context)
    return None


def _looks_like_bom_or_rag_leak(answer: str) -> bool:
    text = (answer or "").lower()
    if "{" in text and ("\"id\"" in text or "\"status\"" in text or "\"items\"" in text):
        return True
    if "тип данных:" in text or "страница crm:" in text:
        return True
    if re.search(r"\bbom\b", text) or "позиций в bom" in text or "разворот" in text:
        return True
    if re.search(r"level\s*[1-9]", text) and ("позиц" in text or "bom" in text):
        return True
    markers = (
        "спецификац",
        "краткий список",
        "wheel valve",
        "tyre pressure",
        "part number",
        "сборка:",
        "источники:",
        "chunk ",
        ".pdf",
        "артикул",
    )
    return sum(1 for m in markers if m in text) >= 2 or ("спецификац" in text and "количество" in text)


def _strip_sources_block(answer: str) -> str:
    text = (answer or "").strip()
    if not text:
        return ""
    text = re.split(r"\n\s*(?:Источники|Sources)\s*:\s*", text, maxsplit=1, flags=re.IGNORECASE)[0]
    text = re.sub(r"(?:Источники|Sources)\s*:\s*\[[\d,\s]+\]\.?\s*$", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\n\s*\[\d+\][^\n]*", "", text)
    return text.strip()


def _facts_for_llm(context: dict[str, Any]) -> str:
    """Человекочитаемые факты экрана для LLM (без сырого JSON)."""
    return _build_page_digest(context)


def _build_page_chat_prompt(question: str, page_title: str | None, facts: str) -> str:
    title = (page_title or "").strip() or "WireFlow"
    return (
        "Ты Виртуальный Димаш — помощник внутри WireFlow.\n"
        "Сотрудник смотрит экран WireFlow и задаёт вопрос по ЭТОМУ экрану.\n"
        "Отвечай ТОЛЬКО по блоку «ДАННЫЕ ЭКРАНА» ниже.\n"
        "Можно отвечать на ЛЮБОЙ вопрос по этим данным: сколько, кто, статусы, сроки, сравнения, выводы.\n"
        "Если данных не хватает — скажи чего не хватает.\n"
        "ЗАПРЕЩЕНО: BOM, спецификации деталей, разворот Excel, CAD, PDF-источники, выдуманные артикулы.\n"
        "Не пиши блок «Источники». Ответ коротко, по-русски, как человеку.\n\n"
        f"Экран: {title}\n\n"
        f"=== ДАННЫЕ ЭКРАНА ===\n{facts}\n=== КОНЕЦ ДАННЫХ ===\n\n"
        f"Вопрос сотрудника: {question.strip()}\n\n"
        "Твой ответ:"
    )


@router.get("/health")
async def dimash_health():
    client = _client()
    base = await client.health()
    crm = await client.crm_health()
    return {
        **(base if isinstance(base, dict) else {"ai": base}),
        "crm": crm,
        "ask_crm_ready": bool(isinstance(crm, dict) and crm.get("ok")),
    }


@router.post("/ask-crm")
async def ask_crm(body: DimashAskCrm, request: Request, db: Session = Depends(get_db)):
    """Вопрос по живым данным CRM (AI ask-crm → CRM API), без BOM/docs."""
    user = require_user(request)
    question = body.question.strip()
    if not question:
        raise HTTPException(status_code=400, detail="Пустой вопрос")

    result = await _client().ask_crm(question)
    answer = _strip_sources_block(str(result.get("answer") or "")).strip()
    ok = bool(result.get("ok") and answer)
    if not ok:
        answer = answer or "Не удалось получить ответ по данным WireFlow."

    log_audit(
        db,
        request=request,
        actor=user,
        action="dimash.ask_crm",
        entity_type="dimash",
        entity_id="crm",
        meta={
            "question": question[:200],
            "ok": ok,
            "tools": (result.get("tools") or [])[:10] if isinstance(result, dict) else [],
            "mode": result.get("mode") if isinstance(result, dict) else "crm",
        },
    )
    db.commit()
    return {
        "ok": ok,
        "answer": answer,
        "analysis": bool(result.get("analysis")) if isinstance(result, dict) else ok,
        "mode": "crm",
        "tools": result.get("tools") if isinstance(result, dict) else [],
        "sources": [],
        "via": "ask_crm",
    }


@router.post("/ask-page")
async def ask_page(body: DimashAskPage, request: Request, db: Session = Depends(get_db)):
    """Вопрос из FAB: карточка экрана + поиск по CRM (номер PR/заявки, ask-crm)."""
    from backend.services.dimash_context_service import (
        enrich_page_context,
        local_entity_summary,
        local_people_answer,
        resolve_question_entity,
    )

    user = require_user(request)
    question = body.question.strip()
    if not question:
        raise HTTPException(status_code=400, detail="Пустой вопрос")
    page = (body.page or "").strip()[:256]
    ctx = enrich_page_context(db, user, _truncate_context(body.context))
    ctx = resolve_question_entity(db, user, question, ctx)
    kind = _page_data(ctx).get("kind")
    denied = _page_data(ctx).get("db_access_denied")
    facts = _facts_for_llm(ctx)

    answer = ""
    used = "ask_context"
    err = ""

    # ACL: без доступа к карточке — отказ, без утечки данных с фронта.
    if denied:
        used = "acl_denied"
        answer = f"Нет доступа к данным: {denied}."
    else:
        # Типовые «кто…» / сводка по найденной сущности из БД.
        people_ans = local_people_answer(question, ctx)
        if people_ans:
            used = "local_people"
            answer = people_ans
        else:
            summary = local_entity_summary(question, ctx)
            if summary and _page_data(ctx).get("db_enriched"):
                used = "local_db"
                answer = summary

        if not answer:
            # Вопросы про CRM — по всей базе через AI ask-crm.
            if _looks_like_crm_question(question):
                crm = await _client().ask_crm(question)
                crm_ans = _strip_sources_block(str(crm.get("answer") or "")).strip()
                if crm.get("ok") and crm_ans and not _answer_misses_page_facts(crm_ans):
                    used = "ask_crm"
                    answer = crm_ans

            # Иначе (или ask-crm пуст/мимо) — факты открытого экрана / подгруженной карточки.
            if not answer:
                result = await _client().ask_context(
                    question,
                    facts,
                    options={"bom": False, "rag": False, "cad": False},
                )
                if result.get("ok") and result.get("answer"):
                    answer = _strip_sources_block(str(result["answer"]))
                    used = "ask_context"
                else:
                    err = str(result.get("answer") or "empty")[:300]
                    used = "chat"
                    prompt = _build_page_chat_prompt(question, body.page_title, facts)
                    chat_result = await _client().ask_via_chat(prompt)
                    if chat_result.get("ok") and chat_result.get("answer"):
                        answer = _strip_sources_block(str(chat_result["answer"]))
                    else:
                        err = (err + " | " + str(chat_result.get("answer") or "")).strip(" |")[:300]

                if answer and _answer_misses_page_facts(answer) and not _looks_like_bom_or_rag_leak(answer):
                    crm = await _client().ask_crm(question)
                    crm_ans = _strip_sources_block(str(crm.get("answer") or "")).strip()
                    if crm.get("ok") and crm_ans and not _answer_misses_page_facts(crm_ans):
                        used = "ask_crm"
                        answer = crm_ans

            if (not answer) or _looks_like_bom_or_rag_leak(answer):
                used = "local"
                answer = (
                    local_entity_summary(question, ctx)
                    or _local_page_answer(question, ctx)
                    or _human_summary_answer(ctx)
                )

            if _looks_like_bom_or_rag_leak(answer):
                used = "summary"
                answer = _human_summary_answer(ctx)

    log_audit(
        db,
        request=request,
        actor=user,
        action="dimash.ask_page",
        entity_type="dimash",
        entity_id=page[:64] or "page",
        meta={
            "page": page,
            "kind": kind,
            "via": used,
            "db_enriched": bool(_page_data(ctx).get("db_enriched")),
            "chat_err": err[:120] if err else None,
        },
    )
    db.commit()

    analysis = used in {"ask_context", "chat", "ask_crm", "local_db"} and not _looks_like_bom_or_rag_leak(
        answer
    )
    if used in {"local", "summary"}:
        answer = (
            f"{answer}\n\n"
            "⚠️ Не LLM-анализ: AI не ответил по контексту страницы. "
            "Проверьте /api/integration/ask-context."
        )

    return {
        "ok": True,
        "answer": answer,
        "sources": [],
        "via": used,
        "analysis": analysis,
        "mode": "crm" if used in {"ask_crm", "local_db"} else ("context_only" if analysis else used),
    }


@router.post("/chats")
async def create_chat(body: DimashChatCreate, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    try:
        chat = await _client().create_chat(body.title or "Виртуальный Димаш")
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Не удалось создать чат: {exc}") from exc
    log_audit(
        db,
        request=request,
        actor=user,
        action="dimash.chat_created",
        entity_type="dimash",
        entity_id=str(chat.get("id") or ""),
        meta={"title": chat.get("title")},
    )
    db.commit()
    return chat


@router.get("/chats/{chat_id}/messages")
async def list_messages(chat_id: str, request: Request):
    require_user(request)
    from backend.integration.dimash_overlay import merge_messages
    from backend.integration.file_qa import sanitize_chat_messages

    ai_messages: list[dict[str, Any]] = []
    try:
        ai_messages = list(await _client().list_chat_messages(chat_id) or [])
    except Exception:
        # AI может быть недоступен — отдадим хотя бы локальные разборы файлов
        ai_messages = []
    return sanitize_chat_messages(merge_messages(ai_messages, chat_id))


@router.get("/chats/{chat_id}/uploads")
async def list_uploads(chat_id: str, request: Request):
    require_user(request)
    from backend.integration.dimash_overlay import list_chat_files_meta

    crm_files = list_chat_files_meta(chat_id)
    ai_files: list[dict[str, Any]] = []
    try:
        ai_files = list(await _client().list_chat_uploads(chat_id) or [])
    except Exception:
        ai_files = []
    # CRM-память чата — первая; AI uploads без дублей имён
    seen = {str(u.get("filename") or u.get("name") or "").lower() for u in crm_files}
    merged = list(crm_files)
    for u in ai_files:
        if not isinstance(u, dict):
            continue
        name = str(u.get("filename") or u.get("name") or u.get("original_name") or "")
        key = name.lower()
        if key and key in seen:
            continue
        if key:
            seen.add(key)
        merged.append(u)
    return merged


async def _validated_file_payloads(files: list[UploadFile]) -> list[tuple[str, bytes, str]]:
    if not files:
        return []
    if len(files) > MAX_DIMASH_FILES:
        raise HTTPException(status_code=400, detail=f"Не больше {MAX_DIMASH_FILES} файлов за раз")
    settings = get_settings()
    max_bytes = settings.wiretech_max_attachment_mb * 1024 * 1024
    tmp = Path(tempfile.mkdtemp(prefix="dimash_"))
    payloads: list[tuple[str, bytes, str]] = []
    try:
        for upload in files:
            if not upload.filename:
                continue
            path, filename, mime, _size = save_validated_upload(upload, tmp, max_bytes=max_bytes)
            payloads.append((filename, path.read_bytes(), mime))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return payloads


async def _answer_from_chat_files(
    chat_id: str,
    text: str,
    *,
    extracted: dict[str, str],
    display_names: list[str] | None = None,
) -> tuple[str, str]:
    """Ответ строго по текстам файлов чата (без BOM/RAG платформы)."""
    from backend.integration.file_qa import (
        _answer_scale_quantity,
        answer_from_file_texts,
        build_context_text_from_map,
        is_model_context_error,
    )

    has_text = any((v or "").strip() for v in (extracted or {}).values())
    answer = ""
    via = "crm_file_qa"
    local = answer_from_file_texts(text, extracted) if has_text else ""
    scaled = _answer_scale_quantity(text, extracted) if has_text else None
    if scaled:
        return scaled, "crm_file_qa"
    if has_text:
        context_text = build_context_text_from_map(
            extracted, question=text, max_chars=14_000
        )
        prompt_q = (
            "Ответь ТОЛЬКО по тексту вложений ниже. "
            "Не используй BOM, базу знаний и WireFlow. "
            "Если в файле нет ответа — скажи прямо.\n\n"
            f"Вопрос: {(text or '').strip()}"
        )
        result = await _client().ask_context(
            prompt_q,
            context_text,
            options={"bom": False, "rag": False, "cad": False},
        )
        raw = str(result.get("answer") or "")
        if result.get("ok") and raw.strip() and not is_model_context_error(raw):
            cleaned = _strip_sources_block(raw)
            if _looks_like_bom_or_rag_leak(cleaned):
                answer = local or answer_from_file_texts(text, extracted)
                via = "crm_file_qa"
            else:
                answer = cleaned
                via = "ask_context"
        if not answer.strip():
            answer = local or answer_from_file_texts(text, extracted)
            via = "crm_file_qa"
    else:
        names = display_names or list((extracted or {}).keys())
        answer = (
            "Файлы в чате есть, но текст из них не извлечён "
            f"({', '.join(names[:5]) or 'без имени'}). "
            "Нужен PDF/Excel/DOCX/TXT с текстом (не скан-картинка)."
        )
    return answer, via


async def _reply_file_mode(
    chat_id: str,
    text: str,
    *,
    payloads: list[tuple[str, bytes, str]],
    stored: dict[str, str],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    from backend.integration.dimash_overlay import append_exchange, merge_messages, save_chat_files
    from backend.integration.file_qa import display_user_with_files, extract_files_map, sanitize_chat_messages

    extracted = dict(stored)
    mime_by_name: dict[str, str] = {}
    new_names: list[str] = []
    if payloads:
        new_map = extract_files_map(payloads)
        extracted.update(new_map)
        for name, _data, mime in payloads:
            mime_by_name[name] = mime
            new_names.append(name)
        save_chat_files(chat_id, extracted=new_map, mime_by_name=mime_by_name)

    if not extracted:
        raise HTTPException(
            status_code=400,
            detail="Режим «По файлу»: прикрепите PDF/Excel/DOCX/TXT или используйте файл из памяти чата.",
        )

    file_names = list(extracted.keys())
    display_user = display_user_with_files(
        text, new_names if new_names else (file_names if stored and not payloads else [])
    )
    if not new_names and stored:
        display_user = text

    answer, via = await _answer_from_chat_files(
        chat_id, text, extracted=extracted, display_names=file_names
    )
    append_exchange(chat_id, display_user, answer)
    ai_messages: list[dict[str, Any]] = []
    try:
        ai_messages = list(await _client().list_chat_messages(chat_id) or [])
    except Exception:
        ai_messages = []
    messages = sanitize_chat_messages(merge_messages(ai_messages, chat_id))
    meta = {
        "question": text[:200],
        "files": (new_names or file_names)[:MAX_DIMASH_FILES],
        "stored_files": len(file_names),
        "via": via,
        "mode": "file",
        "reused_chat_files": bool(stored) and not payloads,
    }
    return messages, meta


async def _reply_crm_mode(chat_id: str, text: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    from backend.integration.dimash_overlay import append_exchange, merge_messages
    from backend.integration.file_qa import sanitize_chat_messages

    result = await _client().ask_crm(text)
    answer = _strip_sources_block(str(result.get("answer") or "")).strip()
    if not (result.get("ok") and answer) or _answer_misses_page_facts(answer):
        raise HTTPException(status_code=502, detail=answer or "ask-crm не ответил")
    append_exchange(chat_id, text, answer)
    ai_messages: list[dict[str, Any]] = []
    try:
        ai_messages = list(await _client().list_chat_messages(chat_id) or [])
    except Exception:
        ai_messages = []
    messages = sanitize_chat_messages(merge_messages(ai_messages, chat_id))
    return messages, {
        "question": text[:200],
        "files": [],
        "via": "ask_crm",
        "mode": "crm",
        "tools": (result.get("tools") or [])[:10],
    }


async def _reply_chat_mode(
    chat_id: str,
    text: str,
    *,
    mode: str,
    payloads: list[tuple[str, bytes, str]] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    from backend.integration.dimash_overlay import merge_messages
    from backend.integration.file_qa import sanitize_chat_messages

    disable_bom = mode not in {"bom", "auto"}
    disable_rag = mode not in {"bom", "auto"}
    # В режиме BOM/авто можно подмешать текст новых файлов в сообщение
    files = payloads if payloads else None
    try:
        messages = await _client().send_chat_message(
            chat_id,
            text,
            files,
            disable_bom=disable_bom,
            disable_rag=disable_rag,
            disable_cad=True,
        )
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"AI не ответил: {exc}") from exc
    messages = sanitize_chat_messages(merge_messages(list(messages or []), chat_id))
    return messages, {
        "question": text[:200],
        "files": [n for n, _, _ in (payloads or [])][:MAX_DIMASH_FILES],
        "via": "chat",
        "mode": mode,
        "bom": not disable_bom,
        "rag": not disable_rag,
    }


@router.post("/chats/{chat_id}/messages")
async def send_message(
    chat_id: str,
    request: Request,
    db: Session = Depends(get_db),
    content: str = Form(""),
    mode: str = Form("auto"),
    files: Annotated[list[UploadFile], File()] = [],
):
    """Сообщение в чат Димаша.

    Режимы (Form `mode` или префикс в тексте `#файл` / `#bom` / `#crm`):
    - file — только по вложениям чата (PDF/Excel/DOCX/TXT)
    - bom — BOM / спецификации AI
    - crm — живые данные CRM
    - auto — умный выбор
    """
    user = require_user(request)
    from backend.integration.dimash_modes import resolve_dimash_mode
    from backend.integration.dimash_overlay import load_chat_file_texts

    uploads = [f for f in (files or []) if f and f.filename]
    text = (content or "").strip()
    stored = load_chat_file_texts(chat_id)
    stored_names = list(stored.keys())
    payloads = await _validated_file_payloads(uploads)

    resolved, text = resolve_dimash_mode(
        form_mode=mode,
        question=text,
        has_new_files=bool(payloads),
        has_stored_files=bool(stored),
        stored_names=stored_names,
    )
    if not text and not payloads and not (resolved == "file" and stored):
        raise HTTPException(status_code=400, detail="Нужен вопрос или файл")
    if not text and (payloads or stored):
        text = "Разбери прикреплённые файлы и ответь по ним."

    if resolved == "file":
        messages, meta = await _reply_file_mode(
            chat_id, text, payloads=payloads, stored=stored
        )
    elif resolved == "crm":
        # Новые файлы в CRM-режиме всё равно сохраним в память чата на будущее
        if payloads:
            from backend.integration.dimash_overlay import save_chat_files
            from backend.integration.file_qa import extract_files_map

            save_chat_files(
                chat_id,
                extracted=extract_files_map(payloads),
                mime_by_name={n: m for n, _, m in payloads},
            )
        try:
            messages, meta = await _reply_crm_mode(chat_id, text)
        except HTTPException:
            # fallback на чат, если ask-crm пуст
            messages, meta = await _reply_chat_mode(chat_id, text, mode="auto", payloads=None)
    elif resolved == "bom":
        if payloads:
            from backend.integration.dimash_overlay import save_chat_files
            from backend.integration.file_qa import extract_files_map

            save_chat_files(
                chat_id,
                extracted=extract_files_map(payloads),
                mime_by_name={n: m for n, _, m in payloads},
            )
        messages, meta = await _reply_chat_mode(chat_id, text, mode="bom", payloads=payloads or None)
    else:
        # auto без file/crm/bom — общий чат (docs/BOM доступны)
        if payloads:
            # новые файлы в auto уже должны были дать mode=file; страховка
            messages, meta = await _reply_file_mode(
                chat_id, text, payloads=payloads, stored=stored
            )
        else:
            messages, meta = await _reply_chat_mode(chat_id, text, mode="auto", payloads=None)

    log_audit(
        db,
        request=request,
        actor=user,
        action="dimash.message_sent",
        entity_type="dimash",
        entity_id=chat_id,
        meta=meta,
    )
    db.commit()
    return messages


@router.post("/chats/{chat_id}/files")
async def store_chat_files(
    chat_id: str,
    request: Request,
    db: Session = Depends(get_db),
    files: Annotated[list[UploadFile], File()] = [],
):
    """Сохранить вложения в память чата без генерации ответа (для CAD / follow-up)."""
    user = require_user(request)
    from backend.integration.dimash_overlay import list_chat_files_meta, save_chat_files
    from backend.integration.file_qa import extract_files_map

    uploads = [f for f in (files or []) if f and f.filename]
    if not uploads:
        raise HTTPException(status_code=400, detail="Нужен хотя бы один файл")
    payloads = await _validated_file_payloads(uploads)
    extracted = extract_files_map(payloads)
    mime_by_name = {name: mime for name, _data, mime in payloads}
    save_chat_files(chat_id, extracted=extracted, mime_by_name=mime_by_name)
    log_audit(
        db,
        request=request,
        actor=user,
        action="dimash.files_stored",
        entity_type="dimash",
        entity_id=chat_id,
        meta={"files": list(extracted.keys())[:MAX_DIMASH_FILES]},
    )
    db.commit()
    return list_chat_files_meta(chat_id)


@router.post("/cad/generate")
async def cad_generate(body: DimashCadGenerate, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    query = body.query.strip()
    chat_id = (body.chat_id or "").strip() or None

    # Подмешать текст файлов из памяти CRM-чата — на AI Platform их нет
    if chat_id:
        from backend.integration.dimash_overlay import load_chat_file_texts
        from backend.integration.file_qa import build_context_text_from_map

        stored = load_chat_file_texts(chat_id)
        if stored:
            ctx = build_context_text_from_map(stored, question=query, max_chars=8_000)
            if ctx:
                query = (
                    f"{query}\n\n"
                    "=== DATASHEET / FILES FROM WIREFLOW CHAT ===\n"
                    f"{ctx}\n"
                    "=== END FILES ==="
                )

    try:
        result = await _client().cad_generate(query, chat_id)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"CAD не ответил: {exc}") from exc

    if chat_id:
        from backend.integration.dimash_overlay import append_exchange

        answer = str(result.get("result") or result.get("answer") or "").strip()
        if not answer and isinstance(result, dict):
            arts = result.get("artifacts")
            if arts:
                answer = f"CAD готов. Файлы: {', '.join(str(v) for v in arts.values() if v)}"
        if not answer:
            answer = "CAD: ответ получен (см. вложения / exports)."
        append_exchange(chat_id, body.query.strip(), answer)

    log_audit(
        db,
        request=request,
        actor=user,
        action="dimash.cad_generate",
        entity_type="dimash",
        entity_id=chat_id or "",
        meta={"query": body.query.strip()[:200], "used_chat_files": bool(chat_id)},
    )
    db.commit()
    return result


@router.get("/exports/{filename}")
async def download_export(filename: str, request: Request):
    require_user(request)
    name = Path(filename).name
    try:
        data, ctype = await _client().download_export(name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Не удалось скачать файл: {exc}") from exc
    return Response(
        content=data,
        media_type=ctype,
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )
