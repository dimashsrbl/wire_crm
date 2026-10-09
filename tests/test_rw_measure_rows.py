"""Длинный текст мероприятия не должен обрезаться фиксированной высотой строки шаблона."""

from __future__ import annotations

from types import SimpleNamespace

from docx import Document
from docx.oxml.ns import qn

from backend.services import rw_service as rw

LONG = "Установить извлеченные контакты в новый корпус коннектора согласно схеме."
SHORT = "Провести проверку жгута на МК-тесте."
THIRD = "Дополнительная проверка после сборки."


def _line(action: str) -> SimpleNamespace:
    return SimpleNamespace(
        action=action,
        assembly_drawing="WT-AR-9282",
        assembly_rev="А",
        component_no="DTP06-4S-E003",
        component_rev="",
        qty="1",
        completed_prod="",
        signed_qc="",
    )


def test_third_measure_does_not_hide_the_long_first_row():
    doc = Document(str(rw.TEMPLATE_PATH))
    table = doc.tables[1]
    lines = [_line(LONG), _line(SHORT), _line(THIRD)]
    rw._fill_measure_rows(table, lines)

    assert len(table.rows) == 4
    for i, action in enumerate((LONG, SHORT, THIRD)):
        tr = table.rows[1 + i]._tr
        height = tr.find(qn("w:trPr")).find(qn("w:trHeight"))
        assert height.get(qn("w:hRule")) == "atLeast"
        text = "".join(node.text or "" for node in tr.iter(qn("w:t")))
        assert action in text
        assert str(i + 1) in text
