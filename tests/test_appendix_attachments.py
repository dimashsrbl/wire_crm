"""Приложение A в Word собирается по загруженным файлам, а не по галочке в форме.

Из-за расхождения галочки и файлов переделка R-00049 ушла в Word без приложения,
хотя три картинки были загружены и видны в карточке.
"""

from __future__ import annotations

import inspect
from types import SimpleNamespace

import pytest

from backend.services import dr_service as dr
from backend.services import rw_service as rw


@pytest.fixture
def files(tmp_path, monkeypatch):
    """Три реальных файла на диске + один путь, которого нет."""
    monkeypatch.setattr(rw, "ROOT_DIR", tmp_path)
    monkeypatch.setattr(dr, "ROOT_DIR", tmp_path)
    made = {}
    for name in ("a.png", "b.png", "c.png"):
        p = tmp_path / name
        p.write_bytes(b"\x89PNG\r\n\x1a\n")
        made[name] = name
    return made


def _rw_att(path, sort_order, kind=None):
    return SimpleNamespace(id=path, path=path, sort_order=sort_order, caption="", kind=kind)


def _rw_row(attachments, has_appendix_a):
    return SimpleNamespace(attachments=attachments, has_appendix_a=has_appendix_a)


def _dr_row(attachments, has_appendix_a):
    return SimpleNamespace(attachments=attachments, has_appendix_a=has_appendix_a)


def test_rw_appendix_is_collected_even_when_checkbox_is_off(files):
    """Случай R-00049: галочка снята, файлы есть — приложение всё равно печатается."""
    row = _rw_row([_rw_att("b.png", 2), _rw_att("a.png", 1)], has_appendix_a=False)
    got = rw._appendix_files(row)
    assert [a.path for a in got] == ["a.png", "b.png"]


def test_rw_appendix_keeps_upload_order(files):
    row = _rw_row([_rw_att("c.png", 3), _rw_att("a.png", 1), _rw_att("b.png", 2)], has_appendix_a=True)
    assert [a.path for a in rw._appendix_files(row)] == ["a.png", "b.png", "c.png"]


def test_rw_appendix_skips_files_missing_on_disk(files):
    row = _rw_row([_rw_att("a.png", 1), _rw_att("gone.png", 2)], has_appendix_a=True)
    assert [a.path for a in rw._appendix_files(row)] == ["a.png"]


def test_rw_appendix_empty_when_checkbox_on_but_nothing_uploaded(files):
    assert rw._appendix_files(_rw_row([], has_appendix_a=True)) == []


def test_dr_appendix_ignores_other_attachment_kinds(files):
    """У DR к заявке цепляются ещё и PDF-результаты — в приложение они не идут."""
    row = _dr_row(
        [
            _rw_att("a.png", 1, kind="appendix_a"),
            _rw_att("b.png", 2, kind="deliverable_pdf"),
        ],
        has_appendix_a=False,
    )
    assert [a.path for a in dr._appendix_files(row)] == ["a.png"]


@pytest.mark.parametrize("service", [rw, dr])
def test_export_prints_appendix_by_files_not_by_flag(service):
    src = inspect.getsource(service.export_docx)
    assert "appendix_files = _appendix_files(row)" in src
    assert "has_appendix = bool(appendix_files)" in src
    # галочка «Да/Нет» и сама вставка картинок опираются на факт наличия файлов
    assert "row.has_appendix_a" not in src


@pytest.mark.parametrize("service", [rw, dr])
def test_upload_marks_request_as_having_appendix(service):
    assert "row.has_appendix_a = True" in inspect.getsource(service.add_attachment)


@pytest.mark.parametrize("service", [rw, dr])
def test_deleting_last_file_clears_the_flag(service):
    src = inspect.getsource(service.delete_attachment)
    assert "row.has_appendix_a = any(" in src


def test_rw_update_cannot_hide_uploaded_appendix():
    src = inspect.getsource(rw.update_rw)
    assert 'row.has_appendix_a = bool(body.get("has_appendix_a")) or bool(row.attachments)' in src


def test_dr_update_cannot_hide_uploaded_appendix():
    src = inspect.getsource(dr.update_dr)
    assert "or bool(_appendix_attachments(row))" in src
