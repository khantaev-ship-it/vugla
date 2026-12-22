"""Генератор логотипа и иконки vugla.

Рендер в Pillow с 4x суперсэмплингом: чистые скругления и на 16 px, и на 1024 px.
Pillow ставится локально в .brandlib (нужен только для сборки ассетов, не прираняется):
    python -m pip install --target .brandlib pillow

Запуск:
    python tools/make_brand.py            # превью вариантов A/B/C в assets_brand/
    python tools/make_brand.py --final B  # vugla_logo.png + vugla.ico
"""

from __future__ import annotations

import math
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / ".brandlib"))

from PIL import Image, ImageDraw  # noqa: E402

OUT_DIR = ROOT / "assets_brand"
SS = 4  # суперсэмплинг

ACCENT = (96, 205, 255)      # #60CDFF — акцент темы blue в виджете
ACCENT_SOFT = (127, 216, 255)
INK_TOP = (43, 51, 66)
INK_BOT = (30, 37, 50)
TILE_TOP = (38, 45, 58)
TILE_BOT = (17, 20, 27)
WHITE = (246, 249, 253)


def _tile(base: int) -> Image.Image:
    """Тёмная плитка Windows-11 стиля: скругление ~22% и мягкая рамка."""
    img = Image.new("RGBA", (base, base), (0, 0, 0, 0))
    dr = ImageDraw.Draw(img)
    grad = Image.new("RGBA", (base, base))
    for y in range(base):
        t = y / base
        top, bot = TILE_TOP, TILE_BOT
        grad.paste(
            tuple(int(top[i] + (bot[i] - top[i]) * t) for i in range(3)) + (255,),
            (0, y, base, y + 1),
        )
    r = int(base * 0.225)
    mask = Image.new("L", (base, base), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, base - 1, base - 1], r, fill=255)
    img.paste(grad, (0, 0), mask)
    dr.rounded_rectangle([1, 1, base - 2, base - 2], r - 1, outline=(96, 108, 128, 150), width=max(1, base // 220))
    return img


def _arc(dr: ImageDraw.ImageDraw, box: list[float], start: float, end: float, width: float, fill) -> None:
    """Дуга со скруглёнными торцами: PIL рисует штрих внутри box, торцы — по средней линии."""
    dr.arc(box, start, end, fill=fill, width=int(round(width)))
    rad = width / 2.0
    rx = (box[2] - box[0]) / 2.0 - rad
    ry = (box[3] - box[1]) / 2.0 - rad
    cx, cy = (box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0
    for ang in (start, end):
        x = cx + math.cos(math.radians(ang)) * rx
        y = cy + math.sin(math.radians(ang)) * ry
        dr.ellipse([x - rad, y - rad, x + rad, y + rad], fill=fill)


def _glyph(img: Image.Image, variant: str) -> None:
    base = img.width
    dr = ImageDraw.Draw(img)
    u = base / 100.0
    cx = cy = base / 2.0

    if variant == "A":
        # карточка метрик: скруглённый прямоугольник + дуга-спидометр
        w, h = 56 * u, 44 * u
        box = [cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2]
        dr.rounded_rectangle(box, 14 * u, fill=(*ACCENT, 255))
        _arc(dr, [cx - 15 * u, cy - 15 * u, cx + 15 * u, cy + 15 * u], 150, 30, 5 * u, (*WHITE, 255))
        dr.ellipse([cx - 2.6 * u, cy - 2.6 * u, cx + 2.6 * u, cy + 2.6 * u], fill=(*WHITE, 255))

    elif variant == "B":
        # «v» внутри разомкнутой шкалы: читается как gauger/monitor, просто и крупно
        ring = 30.0 * u
        box = [cx - ring, cy - ring, cx + ring, cy + ring]
        _arc(dr, box, -30, 210, 5.4 * u, (78, 90, 112, 255))
        _arc(dr, box, -30, 70, 5.4 * u, (*ACCENT, 255))
        stroke = 7.2 * u
        pts = [(cx - 15 * u, cy - 14 * u), (cx, cy + 15 * u), (cx + 15 * u, cy - 14 * u)]
        dr.line(pts, fill=(*WHITE, 255), width=int(stroke), joint="curve")
        for x, y in pts:
            dr.ellipse([x - stroke / 2, y - stroke / 2, x + stroke / 2, y + stroke / 2], fill=(*WHITE, 255))

    elif variant == "C":
        # плоская акцентная плитка с белым «v» и одной риской-шкалой
        r = int(base * 0.24)
        mask = Image.new("L", (base, base), 0)
        ImageDraw.Draw(mask).rounded_rectangle([0, 0, base - 1, base - 1], r, fill=255)
        grad = Image.new("RGBA", (base, base))
        for y in range(base):
            t = y / base
            grad.paste(tuple(int(ACCENT_SOFT[i] + (ACCENT[i] - ACCENT_SOFT[i]) * t) for i in range(3)) + (255,), (0, y, base, y + 1))
        img.paste(grad, (0, 0), mask)
        stroke = 8.0 * u
        pts = [(cx - 15 * u, cy - 14 * u), (cx, cy + 15 * u), (cx + 15 * u, cy - 14 * u)]
        dr.line(pts, fill=(17, 20, 27, 255), width=int(stroke), joint="curve")
        for x, y in pts:
            dr.ellipse([x - stroke / 2, y - stroke / 2, x + stroke / 2, y + stroke / 2], fill=(17, 20, 27, 255))


def render(size: int, variant: str, tile: bool = True) -> Image.Image:
    base = size * SS
    img = _tile(base) if tile else Image.new("RGBA", (base, base), (0, 0, 0, 0))
    _glyph(img, variant)
    return img.resize((size, size), Image.LANCZOS)


def save_ico(path: Path, variant: str, sizes: tuple[int, ...] = (256, 128, 64, 48, 32, 16)) -> None:
    tmp = OUT_DIR / "_ico_part.png"
    entries = []
    for s in sizes:
        render(s, variant).save(tmp, "PNG")
        entries.append((s, tmp.read_bytes()))
    tmp.unlink(missing_ok=True)
    out = bytearray(struct.pack("<HHH", 0, 1, len(entries)))
    offset = 6 + 16 * len(entries)
    for s, png in entries:
        out += struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32, len(png), offset)
        offset += len(png)
    for _s, png in entries:
        out += png
    path.write_bytes(bytes(out))


def main() -> None:
    OUT_DIR.mkdir(exist_ok=True)
    args = sys.argv[1:]
    if args and args[0] == "--final":
        variant = args[1] if len(args) > 1 else "B"
        render(512, variant).save(ROOT / "vugla_logo.png", optimize=True)
        save_ico(ROOT / "vugla.ico", variant)
        for s in (48, 32, 16):
            render(s, variant).save(OUT_DIR / f"icon_{s}.png")
        print(f"final variant={variant}")
        return
    for v in ("A", "B", "C"):
        render(256, v).save(OUT_DIR / f"tile_{v}.png")
        print(OUT_DIR / f"tile_{v}.png")


if __name__ == "__main__":
    main()
