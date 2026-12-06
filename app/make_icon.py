"""Draw the app icon: a neon kaleidoscope ring with a play triangle, saved as PNG and ICO."""

from __future__ import annotations

import math
import pathlib

from PIL import Image, ImageChops, ImageDraw, ImageFilter

HERE = pathlib.Path(__file__).resolve().parent
STATIC = HERE / "static"
STATIC.mkdir(exist_ok=True)

SIZE = 512
CENTER = SIZE / 2


def hsv(h: float, s: float, v: float) -> tuple[int, int, int]:
    import colorsys
    r, g, b = colorsys.hsv_to_rgb(h % 1.0, s, v)
    return int(r * 255), int(g * 255), int(b * 255)


def build() -> Image.Image:
    # background: radial gradient
    bg = Image.new("RGB", (SIZE, SIZE), (10, 12, 18))
    px = bg.load()
    for y in range(SIZE):
        for x in range(SIZE):
            dx = (x - CENTER) / CENTER
            dy = (y - CENTER) / CENTER
            d = min(1.0, math.hypot(dx, dy))
            k = 1 - d
            px[x, y] = (
                int(10 + 18 * k * k),
                int(10 + 8 * k * k),
                int(20 + 46 * k * k),
            )

    segments = 14
    crisp = Image.new("RGB", (SIZE, SIZE), (0, 0, 0))
    cd = ImageDraw.Draw(crisp)

    for i in range(segments):
        angle = 2 * math.pi * i / segments
        color = hsv(i / segments, 1.0, 1.0)
        for layer, radius in enumerate((198, 166)):
            a0 = math.degrees(angle) - 7.5
            a1 = math.degrees(angle) + 7.5
            box = [CENTER - radius, CENTER - radius, CENTER + radius, CENTER + radius]
            cd.arc(box, a0, a1, fill=color, width=30 - layer * 6)

    # inner ring, denser and brighter
    for i in range(segments * 3):
        angle = i / (segments * 3)
        color = hsv(angle, 0.95, 1.0)
        a0 = math.degrees(2 * math.pi * angle)
        cd.arc([CENTER - 112, CENTER - 112, CENTER + 112, CENTER + 112],
               a0, a0 + 8, fill=color, width=16)

    glowing = crisp.filter(ImageFilter.GaussianBlur(20))
    body = ImageChops.screen(bg, glowing)
    body = ImageChops.screen(body, crisp.filter(ImageFilter.GaussianBlur(3)))

    # centre disc
    d = ImageDraw.Draw(body)
    d.ellipse([CENTER - 78, CENTER - 78, CENTER + 78, CENTER + 78], fill=(8, 9, 14))
    d.ellipse([CENTER - 78, CENTER - 78, CENTER + 78, CENTER + 78], outline=(70, 82, 108), width=2)

    # play triangle
    tri = [(CENTER - 24, CENTER - 36), (CENTER - 24, CENTER + 36), (CENTER + 36, CENTER)]
    d.polygon(tri, fill=(46, 230, 168))

    return body


def main() -> None:
    icon = build()
    icon.save(STATIC / "icon.png")
    icon.resize((180, 180), Image.LANCZOS).save(STATIC / "apple-touch-icon.png")
    icon.save(HERE / "icon.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print("wrote", STATIC / "icon.png", "and", HERE / "icon.ico")


if __name__ == "__main__":
    main()
