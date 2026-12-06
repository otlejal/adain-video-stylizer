import io
import pathlib

import httpx
from PIL import Image

BASE = "http://127.0.0.1:7860"
OUT = pathlib.Path(r"C:\Users\otlejal\Documents\Проект по умолчанию\work\adain\app\outputs")

cams = httpx.get(BASE + "/api/cameras", timeout=30).json()["cameras"]
httpx.post(BASE + "/api/realtime/start", timeout=180, json={
    "camera": cams[0], "style": "brightkaleido", "alpha": 0.9,
    "width": 640, "height": 480, "quality": 85,
}).raise_for_status()

# let it warm up, then grab a fresh frame
buf = b""
with httpx.stream("GET", BASE + "/api/stream.mjpg", timeout=60) as s:
    for chunk in s.iter_bytes():
        buf += chunk
        if buf.count(b"--frame") >= 6:
            break

start = buf.find(b"\r\n\r\n")
end = buf.find(b"--frame", start)
if start < 0 or end < 0:
    raise SystemExit(f"unexpected stream layout: {len(buf)} bytes, {buf[:80]!r}")
jpeg = buf[start + 4 : end].rstrip(b"\r\n")
img = Image.open(io.BytesIO(jpeg))
img.save(OUT / "camera_frame.png")
print("saved", img.size, (OUT / "camera_frame.png"))

print(httpx.get(BASE + "/api/realtime/status", timeout=30).json())
httpx.post(BASE + "/api/realtime/stop", timeout=30)
