"""Сборка шрифта из описаний штрихов.

Порядок работы: осевые линии штрихов наращиваются до нужной толщины, все штрихи
знака объединяются в один силуэт, затем каждый угол срезается фаской — это и даёт
характерный «промышленный» вид. Получившиеся многоугольники записываются в
таблицу glyf как есть: кривых в шрифте нет вообще, только прямые.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace

from fontTools.fontBuilder import FontBuilder
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import TTFont
from shapely import unary_union
from shapely.geometry import LineString, Polygon
from shapely.geometry.polygon import orient

try:
    from font.glyphs import THIN_STROKE, Glyph, all_glyphs, lowercase_map
except ImportError:  # запуск как скрипт из каталога font/
    from glyphs import THIN_STROKE, Glyph, all_glyphs, lowercase_map

UNITS_PER_EM = 1000
# Уже обычного mono — подпись читается как маркировка, не как Consolas.
ADVANCE = 500
ASCENDER = 820
DESCENDER = -220


@dataclass
class Grid:
    """Пересчёт модульной сетки знака в единицы шрифта."""

    x_left: float
    x_right: float
    y_bottom: float
    y_top: float
    thickness: float

    def point(self, gx: float, gy: float) -> tuple[float, float]:
        x = self.x_left + gx * (self.x_right - self.x_left) / 4.0
        y = self.y_bottom + gy * (self.y_top - self.y_bottom) / 6.0
        return x, y

    def scaled(self, factor: float) -> "Grid":
        return replace(self, thickness=self.thickness * factor)


@dataclass
class Style:
    """Параметры начертания: пропорции, толщина штриха и размер фаски."""

    family: str = "WireTech Mark"
    # Узкий высокий «шильдик»: толстый штрих + крупные фаски — не путать с Arial/Calibri.
    caps: Grid = field(
        default_factory=lambda: Grid(x_left=70, x_right=430, y_bottom=30, y_top=700, thickness=128)
    )
    small: Grid = field(
        default_factory=lambda: Grid(x_left=88, x_right=412, y_bottom=28, y_top=500, thickness=112)
    )
    chamfer: float = 58
    small_chamfer: float = 48


def _stroke_polygon(points: list[tuple[float, float]], thickness: float) -> Polygon:
    """Осевая линия → полоса заданной толщины с плоскими торцами."""
    line = LineString(points)
    return line.buffer(
        thickness / 2.0,
        cap_style="flat",
        join_style="mitre",
        mitre_limit=6.0,
        resolution=1,
    )


def _chamfer_ring(coords: list[tuple[float, float]], size: float) -> list[tuple[float, float]]:
    """Срезает каждый угол контура: угол заменяется короткой наклонной гранью."""
    points = list(coords)
    if points and points[0] == points[-1]:
        points.pop()
    count = len(points)
    if count < 3:
        return points

    result: list[tuple[float, float]] = []
    for index, current in enumerate(points):
        previous = points[index - 1]
        following = points[(index + 1) % count]

        to_prev = (previous[0] - current[0], previous[1] - current[1])
        to_next = (following[0] - current[0], following[1] - current[1])
        length_prev = math.hypot(*to_prev)
        length_next = math.hypot(*to_next)
        if length_prev < 1e-9 or length_next < 1e-9:
            continue

        unit_prev = (to_prev[0] / length_prev, to_prev[1] / length_prev)
        unit_next = (to_next[0] / length_next, to_next[1] / length_next)

        # Почти развёрнутый угол срезать нечего — точка остаётся как есть.
        cross = unit_prev[0] * unit_next[1] - unit_prev[1] * unit_next[0]
        dot = unit_prev[0] * unit_next[0] + unit_prev[1] * unit_next[1]
        if abs(cross) < 1e-6 and dot < 0:
            result.append(current)
            continue

        # Фаска не длиннее половины короткой стороны, иначе грани схлопнутся.
        cut = min(size, length_prev / 2.0, length_next / 2.0)
        result.append((current[0] + unit_prev[0] * cut, current[1] + unit_prev[1] * cut))
        result.append((current[0] + unit_next[0] * cut, current[1] + unit_next[1] * cut))

    return result


def _outline(strokes: Glyph, grid: Grid, chamfer: float) -> list[list[tuple[float, float]]]:
    """Описание знака → список контуров в единицах шрифта."""
    if not strokes:
        return []

    polygons = [
        _stroke_polygon([grid.point(gx, gy) for gx, gy in stroke], grid.thickness)
        for stroke in strokes
    ]
    shape = unary_union(polygons)
    if shape.is_empty:
        return []

    parts = list(getattr(shape, "geoms", [shape]))
    contours: list[list[tuple[float, float]]] = []
    for part in parts:
        if not isinstance(part, Polygon):
            continue
        # Внешний контур по часовой стрелке, внутренние против — как требует glyf.
        part = orient(part.simplify(0.4, preserve_topology=True), sign=-1.0)
        for ring in [part.exterior, *part.interiors]:
            chamfered = _chamfer_ring(list(ring.coords), chamfer)
            if len(chamfered) >= 3:
                contours.append([(round(x), round(y)) for x, y in chamfered])
    return contours


def _pen_glyph(contours: list[list[tuple[float, float]]]):
    pen = TTGlyphPen(None)
    for contour in contours:
        pen.moveTo(contour[0])
        for point in contour[1:]:
            pen.lineTo(point)
        pen.closePath()
    return pen.glyph()


def _glyph_name(char: str) -> str:
    if char == " ":
        return "space"
    if char.isascii() and char.isalpha():
        return char
    digits = {
        "0": "zero", "1": "one", "2": "two", "3": "three", "4": "four",
        "5": "five", "6": "six", "7": "seven", "8": "eight", "9": "nine",
    }
    if char in digits:
        return digits[char]
    return f"uni{ord(char):04X}"


def build_font(style: Style | None = None, *, version: str = "1.000") -> TTFont:
    """Собирает готовый шрифт целиком в памяти."""
    style = style or Style()
    sources = all_glyphs()
    lowercase = lowercase_map()

    glyph_outlines: dict[str, list[list[tuple[float, float]]]] = {
        ".notdef": [
            [(60, 0), (60, 650), (540, 650), (540, 0)],
            [(140, 80), (460, 80), (460, 570), (140, 570)],
        ]
    }
    cmap: dict[int, str] = {}

    for char, strokes in sources.items():
        name = _glyph_name(char)
        thin = THIN_STROKE.get(char, 1.0)
        glyph_outlines[name] = _outline(strokes, style.caps.scaled(thin), style.chamfer * thin)
        cmap[ord(char)] = name

    for lower, upper in lowercase.items():
        if upper not in sources:
            continue
        name = _glyph_name(lower)
        thin = THIN_STROKE.get(upper, 1.0)
        glyph_outlines[name] = _outline(
            sources[upper], style.small.scaled(thin), style.small_chamfer * thin
        )
        cmap[ord(lower)] = name

    order = [".notdef"] + sorted(name for name in glyph_outlines if name != ".notdef")

    builder = FontBuilder(UNITS_PER_EM, isTTF=True)
    builder.setupGlyphOrder(order)
    builder.setupCharacterMap(cmap)
    builder.setupGlyf({name: _pen_glyph(glyph_outlines[name]) for name in order})
    builder.setupHorizontalMetrics({name: (ADVANCE, 0) for name in order})
    builder.setupHorizontalHeader(ascent=ASCENDER, descent=DESCENDER, lineGap=0)

    ps_family = style.family.replace(" ", "")
    builder.setupNameTable(
        {
            "familyName": style.family,
            "styleName": "Regular",
            "uniqueFontIdentifier": f"{ps_family}-Regular:{version}",
            "fullName": f"{style.family} Regular",
            "version": version,
            "psName": f"{ps_family}-Regular",
            "manufacturer": "WireTech",
            "designer": "WireTech",
            "description": "Моноширинный технический шрифт для подписей и маркировки.",
        }
    )
    builder.setupOS2(
        sTypoAscender=ASCENDER,
        sTypoDescender=DESCENDER,
        sTypoLineGap=0,
        usWinAscent=ASCENDER,
        usWinDescent=-DESCENDER,
        sCapHeight=int(style.caps.y_top + style.caps.thickness / 2),
        sxHeight=int(style.small.y_top + style.small.thickness / 2),
        achVendID="WRTC",
        # 9 в разряде пропорций объявляет шрифт моноширинным.
        panose={
            "bFamilyType": 2,
            "bSerifStyle": 11,
            "bWeight": 6,
            "bProportion": 9,
            "bContrast": 2,
            "bStrokeVariation": 2,
            "bArmStyle": 2,
            "bLetterForm": 2,
            "bMidline": 4,
            "bXHeight": 4,
        },
    )
    builder.setupPost(isFixedPitch=1, underlinePosition=-120, underlineThickness=80)
    return builder.font
