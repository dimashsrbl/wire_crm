from __future__ import annotations

import mimetypes
import os
import shlex
import subprocess
import uuid
import zipfile
from pathlib import Path
from fastapi import HTTPException, UploadFile

from backend.config import get_settings

EXECUTABLE_EXTENSIONS = {
    ".bat", ".cmd", ".com", ".cpl", ".dll", ".exe", ".hta", ".jar", ".js",
    ".jse", ".msi", ".ps1", ".scr", ".vbe", ".vbs", ".wsf",
}
MAGIC_BY_EXTENSION: dict[str, tuple[bytes, ...]] = {
    ".pdf": (b"%PDF-",),
    ".png": (b"\x89PNG\r\n\x1a\n",),
    ".jpg": (b"\xff\xd8\xff",),
    ".jpeg": (b"\xff\xd8\xff",),
    ".gif": (b"GIF87a", b"GIF89a"),
    ".webp": (b"RIFF",),
    ".zip": (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08"),
    ".docx": (b"PK\x03\x04",),
    ".docm": (b"PK\x03\x04",),
    ".xlsx": (b"PK\x03\x04",),
    ".xlsm": (b"PK\x03\x04",),
    ".pptx": (b"PK\x03\x04",),
    ".bmp": (b"BM",),
    ".tif": (b"II*\x00", b"MM\x00*"),
    ".tiff": (b"II*\x00", b"MM\x00*"),
    ".rtf": (b"{\\rtf",),
    ".doc": (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",),
    ".xls": (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",),
    ".ppt": (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",),
}
TEXT_EXTENSIONS = {".txt", ".csv", ".md"}

# Документы, которые можно грузить в заявки / оплату / чат / согласования.
DOCUMENT_UPLOAD_SUFFIXES = {
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".gif",
    ".pdf",
    ".doc",
    ".docx",
    ".docm",
    ".xls",
    ".xlsx",
    ".xlsm",
    ".ppt",
    ".pptx",
}


def safe_filename(value: str | None) -> str:
    name = Path((value or "file").replace("\\", "/")).name
    name = "".join(ch for ch in name if ch not in "\r\n\x00" and ord(ch) >= 32).strip(" .")
    return name[:240] or "file"


def _allowed_extensions() -> set[str]:
    raw = get_settings().wiretech_allowed_attachment_extensions
    return {f".{item.strip().lower().lstrip('.')}" for item in raw.split(",") if item.strip()}


def _validate_header(filename: str, header: bytes) -> str:
    ext = Path(filename).suffix.lower()
    if ext in EXECUTABLE_EXTENSIONS:
        raise HTTPException(status_code=415, detail="Исполняемые файлы запрещены")
    if ext not in _allowed_extensions():
        raise HTTPException(status_code=415, detail=f"Файлы {ext or 'без расширения'} запрещены")
    if header.startswith((b"MZ", b"\x7fELF")) or header.startswith(b"#!"):
        raise HTTPException(status_code=415, detail="Обнаружен исполняемый файл")
    signatures = MAGIC_BY_EXTENSION.get(ext)
    if ext == ".pdf":
        # PDF readers accept a short preamble before %PDF- (common in scanner output).
        if b"%PDF-" not in header[:1024]:
            raise HTTPException(status_code=415, detail="Содержимое файла не соответствует расширению")
    elif signatures:
        if not any(header.startswith(signature) for signature in signatures):
            raise HTTPException(status_code=415, detail="Содержимое файла не соответствует расширению")
        if ext == ".webp" and header[8:12] != b"WEBP":
            raise HTTPException(status_code=415, detail="Некорректный WebP")
    elif ext in TEXT_EXTENSIONS:
        if b"\x00" in header:
            raise HTTPException(status_code=415, detail="Ожидался текстовый файл")
    return ext


def _scan(path: Path) -> None:
    command = get_settings().wiretech_antivirus_command.strip()
    if not command:
        return
    args = shlex.split(command, posix=os.name != "nt")
    if not args:
        return
    try:
        result = subprocess.run(
            [*args, str(path)],
            shell=False,
            capture_output=True,
            timeout=get_settings().wiretech_antivirus_timeout_seconds,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise HTTPException(status_code=503, detail="Антивирусная проверка недоступна") from exc
    if result.returncode != 0:
        raise HTTPException(status_code=422, detail="Файл отклонён антивирусом")


def _validate_archive(path: Path, ext: str, max_bytes: int) -> None:
    if ext not in {".zip", ".docx", ".docm", ".xlsx", ".xlsm", ".pptx"}:
        return
    try:
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            if len(names) > 10_000:
                raise HTTPException(status_code=415, detail="Слишком много файлов в архиве")
            if sum(item.file_size for item in archive.infolist()) > max_bytes * 20:
                raise HTTPException(status_code=415, detail="Слишком большой распакованный архив")
            if any(Path(name).suffix.lower() in EXECUTABLE_EXTENSIONS for name in names):
                raise HTTPException(status_code=415, detail="Архив содержит исполняемый файл")
            required_prefix = {
                ".docx": "word/",
                ".docm": "word/",
                ".xlsx": "xl/",
                ".xlsm": "xl/",
                ".pptx": "ppt/",
            }.get(ext)
            if required_prefix and (
                "[Content_Types].xml" not in names
                or not any(name.startswith(required_prefix) for name in names)
            ):
                raise HTTPException(status_code=415, detail="Содержимое файла не соответствует расширению")
    except zipfile.BadZipFile as exc:
        raise HTTPException(status_code=415, detail="Повреждённый ZIP-файл") from exc


def save_validated_upload(
    file: UploadFile,
    destination_dir: Path,
    *,
    max_bytes: int,
) -> tuple[Path, str, str, int]:
    filename = safe_filename(file.filename)
    header = file.file.read(8192)
    file.file.seek(0)
    ext = _validate_header(filename, header)
    destination_dir.mkdir(parents=True, exist_ok=True)
    path = destination_dir / f"{uuid.uuid4().hex}{ext}"
    size = 0
    try:
        with path.open("xb") as output:
            while chunk := file.file.read(1024 * 1024):
                size += len(chunk)
                if size > max_bytes:
                    raise HTTPException(status_code=413, detail="Файл слишком большой")
                output.write(chunk)
        _validate_archive(path, ext, max_bytes)
        _scan(path)
    except Exception:
        path.unlink(missing_ok=True)
        raise
    mime = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    return path, filename, mime, size


def remove_file(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        # DB mutation must not be hidden by an already missing/unremovable file.
        pass
