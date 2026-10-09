"""WireTech Mark — шрифт для подписей (Фамилия И.) в UI; в Word/Excel — PNG."""



from __future__ import annotations



from io import BytesIO

from pathlib import Path



from backend.config import ROOT_DIR



FONT_FAMILY = "WireTech Mark"

FONT_TTF = ROOT_DIR / "frontend" / "static" / "fonts" / "WireTechMark-Regular.ttf"

_FONT_TTF_FALLBACK = ROOT_DIR / "font" / "WireTechMark-Regular.ttf"





def ttf_path() -> Path | None:

    if FONT_TTF.is_file():

        return FONT_TTF

    if _FONT_TTF_FALLBACK.is_file():

        return _FONT_TTF_FALLBACK

    return None





def render_signature_png(

    text: str,

    *,

    font_px: int = 72,

    pad_x: int = 10,

    pad_y: int = 6,

    fill: tuple[int, int, int, int] = (18, 20, 22, 255),

) -> bytes | None:

    """Растр подписи WireTech Mark (прозрачный фон). None — нет TTF или пустой текст."""

    text = (text or "").strip()

    path = ttf_path()

    if not text or not path:

        return None

    from PIL import Image, ImageDraw, ImageFont



    font = ImageFont.truetype(str(path), font_px)

    probe = Image.new("RGBA", (8, 8), (0, 0, 0, 0))

    draw = ImageDraw.Draw(probe)

    left, top, right, bottom = draw.textbbox((0, 0), text, font=font)

    w = max(1, right - left + pad_x * 2)

    h = max(1, bottom - top + pad_y * 2)

    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))

    ImageDraw.Draw(img).text((pad_x - left, pad_y - top), text, font=font, fill=fill)

    buf = BytesIO()

    img.save(buf, format="PNG")

    return buf.getvalue()





def apply_docx_run_mark(run) -> None:

    """Запасной путь: имя шрифта на run (если нет PNG)."""

    from docx.oxml.ns import qn

    from docx.shared import Pt



    run.font.name = FONT_FAMILY

    try:

        run.font.size = run.font.size or Pt(12)

    except Exception:

        pass

    r = run._element

    rPr = r.get_or_add_rPr()

    rFonts = rPr.get_or_add_rFonts()

    for attr in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):

        rFonts.set(qn(attr), FONT_FAMILY)





def set_docx_cell_signature(cell, text: str, *, height_pt: float = 13.0) -> None:

    """Подпись в ячейке Word: PNG с WireTech Mark (видно без установки шрифта)."""

    text = (text or "").strip()

    png = render_signature_png(text) if text else None

    # очистить ячейку

    for p in cell.paragraphs:

        for r in p.runs:

            r.text = ""

    paragraphs = cell.paragraphs

    if not paragraphs:

        cell.text = ""

        paragraphs = cell.paragraphs

    p0 = paragraphs[0]

    if png:

        from docx.shared import Pt



        run = p0.add_run()

        run.add_picture(BytesIO(png), height=Pt(height_pt))

        return

    if not text:

        return

    run = p0.add_run(text)

    apply_docx_run_mark(run)





def apply_xlsx_cell_mark(cell, *, size: int = 12) -> None:

    from openpyxl.styles import Font



    prev = cell.font

    cell.font = Font(

        name=FONT_FAMILY,

        size=size,

        bold=bool(getattr(prev, "bold", False)),

        italic=bool(getattr(prev, "italic", False)),

        color=prev.color if getattr(prev, "color", None) else None,

    )





def set_xlsx_signature(

    ws,

    addr: str,

    value: str | None,

    *,

    size: int = 12,

    display_height_px: int = 22,

) -> None:

    """Подпись в Excel: PNG в ячейке (xlsx не встраивает кастомные шрифты)."""

    if value is None:

        return

    from openpyxl.utils.cell import coordinate_to_tuple, get_column_letter



    r, c = coordinate_to_tuple(addr)

    anchor = addr

    target = ws[addr]

    for m in ws.merged_cells.ranges:

        if m.min_row <= r <= m.max_row and m.min_col <= c <= m.max_col:

            anchor = f"{get_column_letter(m.min_col)}{m.min_row}"

            target = ws[anchor]

            break



    text = str(value).strip()

    png = render_signature_png(text) if text else None

    if not png:

        target.value = value

        apply_xlsx_cell_mark(target, size=size)

        return



    # Текст не дублируем — иначе на ПК без шрифта виден «обычный» fallback поверх/вместо картинки.

    target.value = None

    try:

        from openpyxl.drawing.image import Image as XLImage

    except ImportError:

        target.value = value

        apply_xlsx_cell_mark(target, size=size)

        return



    stream = BytesIO(png)

    img = XLImage(stream)

    if img.height and img.height > 0:

        ratio = display_height_px / float(img.height)

        img.width = max(1, int(img.width * ratio))

        img.height = display_height_px

    img.anchor = anchor

    ws.add_image(img)


