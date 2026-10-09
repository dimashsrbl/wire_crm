"""Извлечение текста из вложений для обхода блокировки multipart к AI Platform."""

from __future__ import annotations

import io
from pathlib import Path

MAX_CHARS_PER_FILE = 120_000
MAX_CHARS_TOTAL = 250_000


def extract_file_text(filename: str, data: bytes) -> str | None:
    """Вернуть текстовое содержимое файла или None, если извлечь нельзя."""
    name = Path(filename or "file").name
    ext = Path(name).suffix.lower()
    if not data:
        return None
    try:
        if ext in {".txt", ".md", ".csv", ".log"}:
            return _decode_text(data)
        if ext == ".xlsx":
            return _xlsx_text(data)
        if ext == ".pdf":
            return _pdf_text(data)
        if ext in {".docx", ".docm"}:
            return _docx_text(data)
        if ext in {".png", ".jpg", ".jpeg", ".gif", ".webp", ".zip", ".pptx"}:
            return None  # бинарники без OCR / без разбора
    except Exception:
        return None
    return None


def build_message_with_files(question: str, files: list[tuple[str, bytes, str]]) -> str:
    """Собрать JSON-сообщение: вопрос + текст извлечённых файлов."""
    parts: list[str] = [
        "ВНИМАНИЕ: это вопрос по ПРИКРЕПЛЁННЫМ файлам из WireFlow.",
        "Отвечай ТОЛЬКО по содержимому блоков --- FILE: ... --- ниже.",
        "ЗАПРЕЩЕНО: BOM explode, разворот спецификаций из базы знаний, выдуманные артикулы.",
        "Не пиши блок «Источники».",
    ]
    q = (question or "").strip()
    if q:
        parts.append(f"Вопрос сотрудника: {q}")
    used = 0
    notes: list[str] = []
    extracted = 0
    for filename, data, _ctype in files:
        name = Path(filename or "file").name
        ext = Path(name).suffix.lower()
        text = extract_file_text(name, data)
        if text is None:
            if ext in {".png", ".jpg", ".jpeg", ".gif", ".webp"}:
                notes.append(
                    f"[файл {name}: картинки пока не читаются — приложите PDF/DOCX/XLSX/TXT]"
                )
            elif ext in {".zip", ".pptx"}:
                notes.append(
                    f"[файл {name}: этот формат не разбирается — приложите PDF/DOCX/XLSX/TXT]"
                )
            else:
                notes.append(
                    f"[файл {name}: не удалось извлечь текст — нужен PDF, DOCX, XLSX или TXT]"
                )
            continue
        text = text.strip()
        if not text:
            notes.append(f"[файл {name}: в файле нет извлекаемого текста (скан/пустой)]")
            continue
        if len(text) > MAX_CHARS_PER_FILE:
            text = text[:MAX_CHARS_PER_FILE] + "\n…[обрезано]"
        if used + len(text) > MAX_CHARS_TOTAL:
            remain = max(0, MAX_CHARS_TOTAL - used)
            if remain > 500:
                text = text[:remain] + "\n…[обрезано по лимиту]"
                parts.append(f"--- FILE: {name} ---\n{text}")
                used += len(text)
                extracted += 1
            notes.append("[часть файлов не влезла в лимит контекста]")
            break
        parts.append(f"--- FILE: {name} ---\n{text}")
        used += len(text)
        extracted += 1
    parts.extend(notes)
    body = "\n\n".join(parts).strip()
    if files and extracted == 0:
        hint = (
            "Не удалось прочитать содержимое файлов (firewall режет прямую загрузку на AI, "
            "CRM умеет только текст из PDF/DOCX/XLSX/TXT). Пересохраните файл в эти форматы."
        )
        return f"{q}\n\n{hint}".strip() if q else hint
    if extracted:
        parts.append("Ответь по файлам выше, коротко и по делу.")
        body = "\n\n".join(parts).strip()
    return body or question


def _decode_text(data: bytes) -> str:
    for enc in ("utf-8", "cp1251", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _xlsx_text(data: bytes) -> str:
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    chunks: list[str] = []
    try:
        for sheet in wb.worksheets:
            chunks.append(f"[sheet: {sheet.title}]")
            rows_out = 0
            for row in sheet.iter_rows(values_only=True):
                vals = ["" if v is None else str(v).strip() for v in row]
                if not any(vals):
                    continue
                chunks.append("\t".join(vals))
                rows_out += 1
                if rows_out >= 4000:
                    chunks.append("…[строки листа обрезаны]")
                    break
    finally:
        wb.close()
    return "\n".join(chunks)


def _pdf_text(data: bytes) -> str:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    pages: list[str] = []
    for i, page in enumerate(reader.pages[:80]):
        try:
            t = (page.extract_text() or "").strip()
        except Exception:
            t = ""
        if t:
            pages.append(f"[page {i + 1}]\n{t}")
    return "\n\n".join(pages)


def _docx_text(data: bytes) -> str:
    # docx = zip + word/document.xml
    import html
    import re
    import zipfile

    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        xml = zf.read("word/document.xml").decode("utf-8", errors="replace")
    texts = re.findall(r"<w:t[^>]*>(.*?)</w:t>", xml, flags=re.DOTALL)
    cleaned: list[str] = []
    for raw in texts:
        t = html.unescape(re.sub(r"<[^>]+>", "", raw))
        t = re.sub(r"\s+", " ", t).strip()
        if t:
            cleaned.append(t)
    body = "\n".join(cleaned).strip()
    # защита от утечки сырого XML, если разбор не удался
    if "<w:" in body or "<tbl" in body:
        return ""
    return body
