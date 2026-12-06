"""Download a small, diverse, CC0 content set from Wikimedia Commons for fast-style training.

Only files in the CC-Zero category are taken, so nothing here carries attribution obligations.
"""

from __future__ import annotations

import io
import json
import pathlib
import urllib.parse
import urllib.request

from PIL import Image

OUT = pathlib.Path(__file__).resolve().parent / "assets" / "content"
OUT.mkdir(parents=True, exist_ok=True)

TERMS = ["portrait", "landscape", "street", "architecture", "food",
         "animal", "flower", "mountain", "sea", "city"]
PER_TERM = 9
UA = {"User-Agent": "adain-video-stylizer/1.0 (training content set)"}
API = "https://commons.wikimedia.org/w/api.php"
CREDITS: list[tuple[str, str]] = []


def search(term: str) -> list[dict]:
    params = {
        "action": "query", "format": "json", "generator": "search",
        "gsrsearch": f'filetype:bitmap incategory:"CC-Zero" {term}',
        "gsrnamespace": "6", "gsrlimit": str(PER_TERM * 4),
        "prop": "imageinfo", "iiprop": "url|extmetadata", "iiurlwidth": "640",
    }
    req = urllib.request.Request(f"{API}?{urllib.parse.urlencode(params)}", headers=UA)
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = json.loads(resp.read().decode())
    return list(data.get("query", {}).get("pages", {}).values())


def fetch(url: str) -> bytes:
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=60) as resp:
        return resp.read()


def main() -> None:
    index = 0
    for term in TERMS:
        try:
            pages = search(term)
        except Exception as exc:  # noqa: BLE001
            print(f"{term}: api failed {exc}")
            continue
        taken = 0
        for page in pages:
            if taken >= PER_TERM:
                break
            info = (page.get("imageinfo") or [{}])[0]
            url = info.get("thumburl") or info.get("url")
            if not url or not url.lower().split("?")[0].endswith((".jpg", ".jpeg", ".png")):
                continue
            try:
                img = Image.open(io.BytesIO(fetch(url))).convert("RGB")
            except Exception:
                continue
            if min(img.size) < 240:
                continue
            scale = 384 / min(img.size)
            if scale < 1:
                img = img.resize((round(img.width * scale), round(img.height * scale)), Image.LANCZOS)
            index += 1
            name = f"{index:03d}_{term}.jpg"
            img.save(OUT / name, quality=88)
            credit = info.get("descriptionurl") or info.get("url", "")
            CREDITS.append((name, credit))
            taken += 1
        print(f"{term}: {taken} images")

    lines = ["# Content set for training", "",
             "All images come from Wikimedia Commons, category CC-Zero (public-domain dedication).",
             "They are used only as content examples when training fast-style models; the MIT",
             "license of this repository applies to the code, not to these files.", ""]
    for name, src in CREDITS:
        lines.append(f"- `{name}` — {src}")
    (OUT / "CREDITS.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    total = sum(p.stat().st_size for p in OUT.glob("*.jpg"))
    print(f"saved {len(CREDITS)} images, {total/1024/1024:.1f} MB")


if __name__ == "__main__":
    main()
