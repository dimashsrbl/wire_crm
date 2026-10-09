# -*- coding: utf-8 -*-
"""Режимы чата Димаша: авто / файл / BOM / CRM."""

from __future__ import annotations

import re
from typing import Literal

DimashMode = Literal["auto", "file", "bom", "crm"]
ALLOWED_MODES = frozenset({"auto", "file", "bom", "crm"})

_MODE_PREFIX_RE = re.compile(
    r"(?is)^\s*(?:#|\/|режим[:\s]+)?(авто|auto|файл|file|files|bom|бо[мm]|crm|срм)\b[:\s\-]*"
)

_FILE_QUESTION_RE = re.compile(
    r"(?i)("
    r"по\s+файл|в\s+файл|из\s+файл|по\s+вложен|в\s+таблиц|по\s+таблиц|"
    r"в\s+excel|в\s+xlsx|в\s+pdf|по\s+pdf|в\s+документ|прикрепл|"
    r"что\s+в\s+(?:файле|таблице|документе)|разбери\s+файл|"
    r"найди\s+в\s+|сколько\s+в\s+файл|по\s+содержани"
    r")"
)

_BOM_QUESTION_RE = re.compile(
    r"(?i)("
    r"\bbom\b|спецификац|разверн|explode|артикул|part\s*number|"
    r"состав\s+издел|дерево\s+издел|сколько\s+деталей|позиции\s+bom|"
    r"входимост|where\s*used|комплектующ"
    r")"
)


def strip_mode_prefix(text: str) -> tuple[str, DimashMode | None]:
    """Снять префикс `#файл` / `/bom` / `режим: crm` из начала сообщения."""
    raw = (text or "").strip()
    if not raw:
        return "", None
    m = _MODE_PREFIX_RE.match(raw)
    if not m:
        return raw, None
    token = m.group(1).lower()
    mapping = {
        "авто": "auto",
        "auto": "auto",
        "файл": "file",
        "file": "file",
        "files": "file",
        "bom": "bom",
        "бом": "bom",
        "боm": "bom",
        "crm": "crm",
        "срм": "crm",
    }
    mode = mapping.get(token)
    rest = raw[m.end() :].strip()
    return rest, mode  # type: ignore[return-value]


def normalize_mode(value: str | None) -> DimashMode:
    v = (value or "auto").strip().lower()
    if v in {"файл", "files", "doc", "docs"}:
        return "file"
    if v in {"бом", "спецификация", "spec"}:
        return "bom"
    if v in {"срм"}:
        return "crm"
    if v in ALLOWED_MODES:
        return v  # type: ignore[return-value]
    return "auto"


def looks_like_file_question(question: str, stored_names: list[str] | None = None) -> bool:
    q = question or ""
    if _FILE_QUESTION_RE.search(q):
        return True
    q_l = q.lower()
    for name in stored_names or []:
        base = (name or "").rsplit(".", 1)[0].lower()
        if len(base) >= 4 and base in q_l:
            return True
        if name and name.lower() in q_l:
            return True
    return False


def looks_like_bom_question(question: str) -> bool:
    return bool(_BOM_QUESTION_RE.search(question or ""))


_CRM_QUESTION_RE = re.compile(
    r"(?i)"
    r"(заявк|просроч|исполнител|инициатор|отдел|эскал|sla|kpi|"
    r"\bpr\b|p-\d+|закуп|логистик|ncr|проект|inbox|дашборд|"
    r"сколько\s+(открыт|активн|просроч|заяв)|"
    r"кто\s+(исполн|закуп|ответствен|на\s+логист)|"
    r"без\s+назначен|средний\s+срок|закрыт|wt-\d{4}-\d+)"
)


def looks_like_crm_question(question: str) -> bool:
    return bool(_CRM_QUESTION_RE.search(question or ""))


def resolve_dimash_mode(
    *,
    form_mode: str | None,
    question: str,
    has_new_files: bool,
    has_stored_files: bool,
    stored_names: list[str] | None = None,
) -> tuple[DimashMode, str]:
    """Итоговый режим + очищенный текст вопроса."""
    clean, from_msg = strip_mode_prefix(question)
    mode = from_msg or normalize_mode(form_mode)

    if mode != "auto":
        return mode, clean or question.strip()

    if has_new_files:
        return "file", clean or "Разбери прикреплённые файлы и ответь по ним."
    if has_stored_files and looks_like_file_question(clean, stored_names):
        return "file", clean
    if looks_like_crm_question(clean):
        return "crm", clean
    if looks_like_bom_question(clean):
        return "bom", clean
    return "auto", clean
