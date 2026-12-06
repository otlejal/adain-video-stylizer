"""Draw the neutral sample image used to render model thumbnails.

A real photo would be better, but shipping one in the repo is a licensing and privacy problem, so
this is a soft gradient scene: smooth enough that every style shows its palette and stroke clearly.
"""

from __future__ import annotations

import math
import pathlib

from PIL import Image, ImageDraw, ImageFilter

HERE = pathlib.Path(__file__).resolve().parent
OUT = HERE / "assets"
OUT.mkdir(exist_ok=True)

W, H = 320, 240


def lerp(a: tuple[int, int, int], b: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))  # type: ignore[return-value]


def build() -> Image.Image:
    img = Image.new("RGB", (W, H), (18, 20, 28))
    px = img.load()
    top, bottom = (58, 74, 120), (168, 120, 96)
    for y in range(H):
        row = lerp(top, bottom, y / (H - 1))
        for x in range(W):
            # soft horizontal light falloff
            k = 0.75 + 0.35 * math.cos((x / W - 0.35) * math.pi)
            px[x, y] = tuple(min(255, int(c * k)) for c in row)

    blobs = Image.new("RGB", (W, H), (0, 0, 0))
    d = ImageDraw.Draw(blobs)
    d.ellipse([40, 40, 150, 170], fill=(240, 214, 180))     # warm mass
    d.ellipse([180, 60, 300, 200], fill=(120, 190, 200))    # cool mass
    d.ellipse([90, 120, 230, 235], fill=(200, 150, 190))    # mid mass
    blobs = blobs.filter(ImageFilter.GaussianBlur(22))

    img = Image.blend(img, Image.blend(img, blobs, 0.75), 0.55)

    # a couple of crisp edges so detail-keeping styles have something to hold on to
    d = ImageDraw.Draw(img)
    d.rectangle([196, 24, 300, 96], outline=(232, 236, 244), width=3)
    d.line([28, 214, 150, 150], fill=(240, 240, 240), width=3)
    d.ellipse([110, 60, 150, 100], outline=(255, 255, 255), width=2)
    return img


if __name__ == "__main__":
    img = build()
    img.save(OUT / "sample.png")
    print("wrote", OUT / "sample.png")
