"""Ответы по содержимому вложений CRM (без BOM/RAG AI Platform)."""

from __future__ import annotations

import re
from pathlib import Path

from backend.integration.file_text import extract_file_text

FILE_BLOCK_RE = re.compile(
    r"--- FILE:\s*(.+?) ---\n(.*?)(?=\n--- FILE:|\n\[файл |\nОтветь по файлам|\Z)",
    re.DOTALL | re.IGNORECASE,
)
QUESTION_RE = re.compile(
    r"Вопрос сотрудника:\s*(.+?)(?=\n\n--- FILE:|\n\n\[файл |\Z)",
    re.DOTALL | re.IGNORECASE,
)


def extract_files_map(files: list[tuple[str, bytes, str]]) -> dict[str, str]:
    out: dict[str, str] = {}
    for filename, data, _ctype in files:
        name = Path(filename or "file").name
        text = extract_file_text(name, data)
        if text and text.strip():
            out[name] = text.strip()
        else:
            out[name] = ""
    return out


def parse_embedded_file_message(content: str) -> tuple[str, dict[str, str]]:
    """Достать вопрос и тексты файлов из служебного промпта, ушедшего в AI."""
    text = content or ""
    question = ""
    mq = QUESTION_RE.search(text)
    if mq:
        question = mq.group(1).strip()
    elif "ВНИМАНИЕ:" not in text and "--- FILE:" not in text:
        question = text.strip()
    files: dict[str, str] = {}
    for m in FILE_BLOCK_RE.finditer(text):
        name = Path(m.group(1).strip()).name
        body = (m.group(2) or "").strip()
        if name:
            files[name] = body
    return question, files


def display_user_with_files(question: str, filenames: list[str]) -> str:
    q = (question or "").strip() or "Разбери прикреплённые файлы."
    names = [Path(n).name for n in filenames if n]
    if not names:
        return q
    return f"{q}\n\n📎 {', '.join(names)}"


def answer_from_file_texts(question: str, files: dict[str, str]) -> str:
    """Короткий ответ строго по текстам файлов (без внешних BOM)."""
    q = (question or "").strip()
    usable = {k: v for k, v in files.items() if (v or "").strip()}
    empty = [k for k, v in files.items() if not (v or "").strip()]

    if not usable:
        names = ", ".join(files.keys()) or "вложение"
        return (
            f"Не удалось прочитать текст из: {names}. "
            "Нужен PDF / DOCX / XLSX / TXT (картинки и старый .xls пока не разбираются). "
            "Прямая загрузка файла на AI режется firewall — CRM читает только текст."
        )

    q_l = q.lower()
    hits = _search_hits(q_l, usable)

    parts: list[str] = []
    if hits:
        parts.append("По файлу(ам), строго из вложения:")
        for name, lines in hits:
            parts.append(f"«{name}»:")
            parts.extend(f"  • {line}" for line in lines[:12])
    else:
        parts.append("Краткое содержимое вложений (AI сюда не ходил — разбор CRM):")
        for name, body in usable.items():
            preview = _preview(body, 1800)
            parts.append(f"«{name}»:\n{preview}")

    if empty:
        parts.append("Не прочитаны: " + ", ".join(empty))

    if q and not hits and _wants_specific(q_l):
        parts.append(
            "Точного совпадения по вопросу в тексте файла не видно — выше полный разбор того, что удалось извлечь."
        )
    return "\n".join(parts).strip()


def build_context_text_from_map(
    mapping: dict[str, str],
    *,
    question: str = "",
    max_chars: int = 12_000,
) -> str:
    """Текст уже извлечённых вложений для ask-context."""
    parts: list[str] = []
    used = 0
    for name, body in (mapping or {}).items():
        if not body:
            parts.append(f"--- FILE: {name} ---\n[текст не извлечён]")
            continue
        chunk = shrink_text_for_question(question, body, max_chars=max(2000, max_chars - used))
        if used + len(chunk) > max_chars:
            remain = max(0, max_chars - used)
            if remain > 400:
                chunk = chunk[:remain] + "\n…[обрезано под лимит модели]"
                parts.append(f"--- FILE: {name} ---\n{chunk}")
            parts.append("[остальные файлы не влезли в контекст модели]")
            break
        parts.append(f"--- FILE: {name} ---\n{chunk}")
        used += len(chunk)
    return "\n\n".join(parts).strip()


def build_context_text_from_files(
    files: list[tuple[str, bytes, str]],
    *,
    question: str = "",
    max_chars: int = 12_000,
) -> str:
    """Текст вложений для ask-context — урезанный под окно Ollama (~8k tokens)."""
    return build_context_text_from_map(
        extract_files_map(files),
        question=question,
        max_chars=max_chars,
    )

def shrink_text_for_question(question: str, body: str, *, max_chars: int = 12_000) -> str:
    """Оставить заголовок + строки, релевантные вопросу (большие BOM не влезают в 8k)."""
    text = (body or "").strip()
    if len(text) <= max_chars:
        return text
    lines = text.splitlines()
    if not lines:
        return text[:max_chars]
    header = lines[0]
    data = lines[1:] if len(lines) > 1 else []
    tokens = _question_tokens(question)
    matched: list[str] = []
    if tokens:
        for ln in data:
            low = ln.lower()
            # достаточно 2 совпадений длинных токенов или 1 очень длинного
            long_toks = [t for t in tokens if len(t) >= 5]
            score = sum(1 for t in long_toks if t in low)
            if score >= 2 or any(len(t) >= 10 and t in low for t in long_toks):
                matched.append(ln)
    if not matched:
        # нет точных хитов — берём начало файла
        head = "\n".join([header, *data[:80]])
        return head[:max_chars] + ("\n…[обрезано]" if len(head) > max_chars else "")

    keep_idx: set[int] = set()
    for ln in matched[:120]:
        i = next((j for j, x in enumerate(data) if x == ln), None)
        if i is None:
            continue
        for j in range(max(0, i - 1), min(len(data), i + 2)):
            keep_idx.add(j)
    selected = [data[i] for i in sorted(keep_idx)]
    out = "\n".join([header, f"[показаны строки по запросу: {len(matched)} совп.]", *selected])
    if len(out) > max_chars:
        out = out[:max_chars] + "\n…[обрезано под лимит модели]"
    return out


def answer_question_from_files(question: str, files: list[tuple[str, bytes, str]]) -> str:
    mapping = extract_files_map(files)
    scaled = _answer_scale_quantity(question, mapping)
    if scaled:
        return scaled
    return answer_from_file_texts(question, mapping)


def is_model_context_error(answer: str) -> bool:
    text = (answer or "").lower()
    return any(
        m in text
        for m in (
            "exceed_context_size",
            "exceeds the available context",
            "n_ctx",
            "ollama http 400",
            "prompt_tokens",
            "модель временно недоступна",
        )
    )


def _question_tokens(question: str) -> list[str]:
    q_l = (question or "").lower()
    stop = {
        "сколько", "какой", "какая", "какие", "найди", "найти", "покажи", "файл",
        "файле", "таблиц", "таблице", "строк", "ответ", "числом", "код", "кодом",
        "разбери", "прикрепл", "вложени", "штук", "количество", "нужно", "чтобы",
        "сделать", "машин", "машина", "комплект", "мне", "для", "это", "этот",
        "control", "box",  # слишком общие — но CONTROL BOX ELECTRICAL COMPONENTS ASSY
        # keep control/box if part of longer phrase matching - actually keep them
    }
    # don't stop control/box - they're part of the part name
    stop -= {"control", "box"}
    tokens = [
        t for t in re.findall(r"[a-zA-Zа-яА-ЯёЁ0-9][a-zA-Zа-яА-ЯёЁ0-9\-_/]{2,}", q_l)
        if t not in stop
    ]
    return tokens


def _answer_scale_quantity(question: str, files: dict[str, str]) -> str | None:
    """«Сколько X на N машин» — умножить qty из строки BOM."""
    q = (question or "").strip()
    q_l = q.lower()
    scale_m = re.search(
        r"(\d+)\s*(?:машин|машина|комплект(?:ов|а)?|vehicle|vehicles|шт|штук)",
        q_l,
    )
    if not scale_m and not any(w in q_l for w in ("сколько", "нужно", "quantity", "qty")):
        return None
    scale = int(scale_m.group(1)) if scale_m else None
    tokens = [t for t in _question_tokens(q) if not t.isdigit()]
    if not tokens:
        return None

    best: tuple[str, str, float] | None = None  # name, line, score
    for name, body in files.items():
        if not body:
            continue
        for ln in body.splitlines():
            low = ln.lower()
            long_toks = [t for t in tokens if len(t) >= 4]
            if not long_toks:
                continue
            score = sum(1 for t in long_toks if t in low)
            if score < max(2, min(3, len(long_toks) // 2)):
                continue
            # предпочитаем строки с полным именем сборки
            if "assy" in " ".join(long_toks) and "assy" not in low:
                score -= 1
            if best is None or score > best[2]:
                best = (name, ln, float(score))

    if not best:
        return None
    name, line, _score = best
    per_one = _guess_qty_per_unit(line)
    if per_one is None:
        return (
            f"В файле «{name}» найдена строка:\n{line.strip()}\n\n"
            "Не удалось однозначно прочитать количество на 1 ед. из строки — "
            "уточните колонку (Total for 1 vehicle / Qty)."
        )
    if scale is None:
        per_s = str(int(per_one)) if float(per_one).is_integer() else str(per_one)
        return (
            f"По файлу «{name}»: на 1 ед. нужно {per_s}.\n"
            f"Строка: {line.strip()}"
        )
    total = per_one * scale
    per_s = str(int(per_one)) if float(per_one).is_integer() else str(per_one)
    tot_s = str(int(total)) if float(total).is_integer() else str(total)
    return (
        f"По файлу «{name}»: «{_part_label_from_line(line, tokens)}» — "
        f"{per_s} на 1 машину.\n"
        f"Для {scale} машин нужно: {tot_s}.\n\n"
        f"Строка BOM: {line.strip()}"
    )


def _part_label_from_line(line: str, tokens: list[str]) -> str:
    low = line.lower()
    for t in sorted(tokens, key=len, reverse=True):
        i = low.find(t)
        if i >= 0:
            # захватим слова вокруг совпадения
            start = i
            while start > 0 and line[start - 1] not in "\t":
                start -= 1
                if i - start > 40:
                    break
            end = min(len(line), i + max(len(t), 60))
            return re.sub(r"\s+", " ", line[start:end]).strip(" \t-")
    return line[:80].strip()


def _guess_qty_per_unit(line: str) -> float | None:
    """Эвристика qty на 1 машину из строки BOM.

    Типичные колонки после имени: Total for 1 QTY, Total for 1 vehicle, Total for 4…
    Берём второе «маленькое» число после текстового блока, иначе первое <= 100.
    """
    # отрежем ведущие индексы уровня: 1 1 1 NAME ...
    rest = re.sub(r"^(?:\d+[ \t]+){0,4}", "", line.strip())
    # числа после названия
    nums = [float(x) for x in re.findall(r"(?<![A-Za-z0-9])(\d+(?:\.\d+)?)(?![A-Za-z0-9\-])", rest)]
    # отфильтровать огромные (мм длины и т.п. часто > 1000) если есть мелкие
    small = [n for n in nums if 0 < n <= 100]
    if not small:
        small = [n for n in nums if 0 < n <= 10000]
    if not small:
        return None
    # Total for 1 QTY и Total for 1 vehicle часто оба = 1
    if len(small) >= 2 and small[0] == small[1]:
        return small[0]
    if 1.0 in small[:3]:
        return 1.0
    return small[0]


def sanitize_chat_messages(messages: list[dict]) -> list[dict]:
    """Убрать служебные промпты и левые BOM-ответы после файловых вопросов."""
    if not messages:
        return []
    out: list[dict] = []
    i = 0
    items = [m for m in messages if isinstance(m, dict)]
    while i < len(items):
        msg = dict(items[i])
        role = msg.get("role")
        content = str(msg.get("content") or "")

        # Локальные разборы CRM (overlay) — не трогаем.
        if msg.get("source") == "crm_file_qa":
            if role == "assistant":
                msg["content"] = _strip_sources(content)
            out.append(msg)
            i += 1
            continue

        if role == "user" and ("--- FILE:" in content or "ВНИМАНИЕ: это вопрос по ПРИКРЕПЛЁННЫМ" in content):
            question, file_map = parse_embedded_file_message(content)
            msg["content"] = display_user_with_files(question, list(file_map.keys()))
            out.append(msg)
            if i + 1 < len(items) and items[i + 1].get("role") == "assistant":
                assistant = dict(items[i + 1])
                if assistant.get("source") == "crm_file_qa":
                    assistant["content"] = _strip_sources(str(assistant.get("content") or ""))
                    out.append(assistant)
                    i += 2
                    continue
                ans = str(assistant.get("content") or "")
                if _looks_like_external_bom(ans) or not ans.strip():
                    assistant["content"] = answer_from_file_texts(question, file_map)
                elif file_map and not _answer_grounded_in_files(ans, file_map):
                    assistant["content"] = answer_from_file_texts(question, file_map)
                else:
                    assistant["content"] = _strip_sources(ans)
                out.append(assistant)
                i += 2
                continue
            i += 1
            continue

        if role == "assistant":
            ans = _strip_sources(content)
            # Не подменяем ответ заглушкой — только чистим sources.
            # (раньше здесь была фраза «прикрепите файл ещё раз», она ломала
            # нормальные ответы по прикреплённому BOM-файлу.)
            msg["content"] = ans
        out.append(msg)
        i += 1
    return out


def _wants_specific(q_l: str) -> bool:
    keys = (
        "сколько", "какой", "какая", "какие", "найди", "найти", "покажи",
        "артикул", "код", "номер", "сумм", "итого", "кто", "где",
    )
    return any(k in q_l for k in keys)


def _search_hits(q_l: str, files: dict[str, str]) -> list[tuple[str, list[str]]]:
    tokens = [
        t for t in re.findall(r"[a-zA-Zа-яА-ЯёЁ0-9][a-zA-Zа-яА-ЯёЁ0-9\-_/]{2,}", q_l)
        if t not in {
            "сколько", "какой", "какая", "какие", "найди", "найти", "покажи", "файл",
            "файле", "таблиц", "таблице", "строк", "ответ", "числом", "код", "кодом",
            "разбери", "прикрепл", "вложени", "штук", "количество",
        }
    ]
    hits: list[tuple[str, list[str]]] = []
    for name, body in files.items():
        lines = [ln.strip() for ln in body.splitlines() if ln.strip()]
        matched: list[str] = []
        if tokens:
            for ln in lines:
                low = ln.lower()
                if any(t in low for t in tokens):
                    matched.append(ln)
        if not matched and any(w in q_l for w in ("сколько строк", "сколько позиций", "итог")):
            data_lines = [ln for ln in lines if not ln.startswith("[")]
            matched = [f"Строк данных: {len(data_lines)}"] + data_lines[:8]
        if matched:
            hits.append((name, matched))
    return hits


def _preview(body: str, limit: int) -> str:
    text = body.strip()
    if len(text) <= limit:
        return text
    return text[:limit] + "\n…[обрезано]"


def _answer_grounded_in_files(answer: str, files: dict[str, str]) -> bool:
    ans = (answer or "").lower()
    if not ans:
        return False
    # уникальные токены из файлов длиной >= 5
    for body in files.values():
        for tok in re.findall(r"[A-Za-zА-Яа-яёЁ0-9\-]{5,}", body):
            if tok.lower() in ans:
                return True
    return False


def _looks_like_external_bom(answer: str) -> bool:
    text = (answer or "").lower()
    if not text:
        return False
    if "найдено в bom" in text or "позиций в bom" in text or "разворот" in text:
        return True
    if re.search(r"\bbom\b", text) and ("позиц" in text or "qty" in text or "шт" in text):
        return True
    if "краткий список" in text and ("wt00" in text or "valve" in text or "tyre" in text):
        return True
    markers = (
        "wheel valve",
        "tyre pressure",
        "arlan",
        "sova",
        "источники:",
        "chunk ",
        "level 1",
        "level 2",
    )
    return sum(1 for m in markers if m in text) >= 2


def _strip_sources(answer: str) -> str:
    text = (answer or "").strip()
    if not text:
        return ""
    text = re.split(r"\n\s*(?:Источники|Sources)\s*:\s*", text, maxsplit=1, flags=re.IGNORECASE)[0]
    text = re.sub(r"(?:Источники|Sources)\s*:\s*\[[\d,\s]+\]\.?\s*$", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\n\s*\[\d+\][^\n]*", "", text)
    return text.strip()
