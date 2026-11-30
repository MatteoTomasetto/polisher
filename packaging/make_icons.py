"""Draw the Polisher icon and write the PNG/ICO/ICNS files used by the app and installers.

Run from the repository root:  python packaging/make_icons.py
"""
from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "src" / "polisher" / "assets"
BUILD = ROOT / "packaging" / "icons"


def sparkle(draw: ImageDraw.ImageDraw, cx: float, cy: float, r: float, fill) -> None:
    """A four-pointed star with concave sides."""
    points = []
    for i in range(8):
        angle = math.pi / 4 * i - math.pi / 2
        radius = r if i % 2 == 0 else r * 0.28
        points.append((cx + radius * math.cos(angle), cy + radius * math.sin(angle)))
    draw.polygon(points, fill=fill)


def draw(size: int = 1024) -> Image.Image:
    scale = 4  # supersample for smooth edges
    s = size * scale
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    # vertical gradient in a rounded square
    top, bottom = (92, 134, 255), (44, 86, 214)
    grad = Image.new("RGBA", (s, s))
    gd = ImageDraw.Draw(grad)
    for y in range(s):
        t = y / (s - 1)
        gd.line([(0, y), (s, y)], fill=tuple(int(a + (b - a) * t) for a, b in zip(top, bottom)) + (255,))
    mask = Image.new("L", (s, s), 0)
    margin = int(s * 0.06)
    ImageDraw.Draw(mask).rounded_rectangle(
        [margin, margin, s - margin, s - margin], radius=int(s * 0.22), fill=255)
    img.paste(grad, (0, 0), mask)
    sparkle(d, s * 0.47, s * 0.53, s * 0.30, (255, 255, 255, 255))
    sparkle(d, s * 0.72, s * 0.28, s * 0.11, (255, 255, 255, 230))
    return img.resize((size, size), Image.LANCZOS)


def main() -> None:
    ASSETS.mkdir(parents=True, exist_ok=True)
    BUILD.mkdir(parents=True, exist_ok=True)
    big = draw(1024)
    big.resize((256, 256), Image.LANCZOS).save(ASSETS / "icon.png")
    big.resize((64, 64), Image.LANCZOS).save(ASSETS / "icon-64.png")
    big.save(BUILD / "polisher.png")
    big.save(BUILD / "polisher.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    big.save(BUILD / "polisher.icns")
    print("icons written to", ASSETS, "and", BUILD)


if __name__ == "__main__":
    main()
