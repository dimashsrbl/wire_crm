"""Загрузка аватара: MIME-алиасы и определение по magic bytes."""

from __future__ import annotations

from io import BytesIO
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException, UploadFile

from backend.services import profile_service as ps


def _jpeg_bytes() -> bytes:
    return b"\xff\xd8\xff\xe0" + b"\x00" * 64


def test_normalize_avatar_mime_aliases() -> None:
    assert ps._normalize_avatar_mime("image/jpg") == "image/jpeg"
    assert ps._normalize_avatar_mime("image/JPEG; charset=binary") == "image/jpeg"
    assert ps._normalize_avatar_mime("image/png") == "image/png"


def test_detect_avatar_ext_from_magic() -> None:
    assert ps._detect_avatar_ext(_jpeg_bytes()) == ".jpg"
    assert ps._detect_avatar_ext(b"\x89PNG\r\n\x1a\nxxxx") == ".png"
    assert ps._detect_avatar_ext(b"not-an-image") is None


def test_save_avatar_accepts_image_jpg_mime(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(
        ps,
        "get_settings",
        lambda: SimpleNamespace(wiretech_max_avatar_mb=5, avatars_path=tmp_path),
    )
    user = SimpleNamespace(id=uuid4(), avatar_path=None)
    commits: list[int] = []

    class DummyDb:
        def commit(self) -> None:
            commits.append(1)

        def refresh(self, _u) -> None:
            return None

    upload = UploadFile(filename="photo.JPG", file=BytesIO(_jpeg_bytes()))
    upload.headers = {"content-type": "image/jpg"}  # type: ignore[attr-defined]
    # Starlette may ignore headers after init — set content_type via private if needed
    object.__setattr__(upload, "headers", {"content-type": "image/jpg"})

    # Force content_type property
    class _U(UploadFile):
        @property
        def content_type(self) -> str:  # type: ignore[override]
            return "image/jpg"

    upload2 = _U(filename="cam", file=BytesIO(_jpeg_bytes()))
    out = ps.save_avatar(DummyDb(), user, upload2)
    assert out.avatar_path
    assert out.avatar_path.endswith(".jpg")
    assert (tmp_path / out.avatar_path).is_file()
    assert commits == [1]
    url = ps.avatar_url_for(out)
    assert url and out.avatar_path.split("/")[-1] in url


def test_save_avatar_rejects_non_image(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(
        ps,
        "get_settings",
        lambda: SimpleNamespace(wiretech_max_avatar_mb=5, avatars_path=tmp_path),
    )
    user = SimpleNamespace(id=uuid4(), avatar_path=None)

    class DummyDb:
        def commit(self) -> None:
            raise AssertionError("must not commit")

        def refresh(self, _u) -> None:
            return None

    class _U(UploadFile):
        @property
        def content_type(self) -> str:  # type: ignore[override]
            return "application/pdf"

    upload = _U(filename="x.pdf", file=BytesIO(b"%PDF-1.4 fake"))
    with pytest.raises(HTTPException) as ei:
        ps.save_avatar(DummyDb(), user, upload)
    assert ei.value.status_code == 400
