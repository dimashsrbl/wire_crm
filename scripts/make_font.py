"""Сборка WireTech Mark → font/ и frontend/static/fonts/."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from font.builder import Style, build_font  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Собрать WireTech Mark")
    parser.add_argument("--thickness", type=float, default=None, help="толщина прописных")
    parser.add_argument("--chamfer", type=float, default=None, help="размер фаски")
    parser.add_argument("--family", default="WireTech Mark")
    parser.add_argument("--version", default="1.100")
    parser.add_argument("--sample", type=Path, default=None, help="PNG-образец (опц.)")
    args = parser.parse_args()

    style = Style(family=args.family)
    if args.thickness is not None:
        style.caps.thickness = args.thickness
        style.small.thickness = max(70.0, args.thickness * 0.88)
    if args.chamfer is not None:
        style.chamfer = args.chamfer
        style.small_chamfer = args.chamfer * 0.83

    font = build_font(style, version=args.version)
    targets = [
        ROOT / "font" / "WireTechMark-Regular.ttf",
        ROOT / "frontend" / "static" / "fonts" / "WireTechMark-Regular.ttf",
    ]
    for path in targets:
        path.parent.mkdir(parents=True, exist_ok=True)
        font.save(str(path))
        print(f"TTF  {path}  ({path.stat().st_size} bytes)")

    # woff2 рядом с ttf
    try:
        font.flavor = "woff2"
        for base in targets:
            woff = base.with_suffix(".woff2")
            font.save(str(woff))
            print(f"WOFF2 {woff}  ({woff.stat().st_size} bytes)")
    except Exception as exc:  # noqa: BLE001
        print(f"woff2 skip: {exc}")

    if args.sample:
        _write_sample(args.sample, targets[0])


def _write_sample(out: Path, ttf: Path) -> None:
    from PIL import Image, ImageDraw, ImageFont

    out.parent.mkdir(parents=True, exist_ok=True)
    text = "Сарбалин Д.  ·  Канафин А.  ·  APP  ·  WireTech Mark"
    img = Image.new("RGB", (1400, 280), (245, 245, 242))
    draw = ImageDraw.Draw(img)
    font = ImageFont.truetype(str(ttf), 54)
    draw.text((40, 100), text, fill=(20, 22, 24), font=font)
    img.save(out)
    print(f"sample {out}")


if __name__ == "__main__":
    main()
