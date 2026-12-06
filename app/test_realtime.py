import time

import httpx

BASE = "http://127.0.0.1:7860"

cams = httpx.get(BASE + "/api/cameras", timeout=30).json()
print("cameras:", cams["cameras"])
if not cams["cameras"]:
    raise SystemExit("no cameras")

cam = cams["cameras"][0]
t0 = time.time()
r = httpx.post(BASE + "/api/realtime/start", timeout=180, json={
    "camera": cam, "style": "brightkaleido", "alpha": 0.9,
    "width": 480, "height": 360, "quality": 80,
})
print("start:", r.status_code, r.text[:200], f"({time.time()-t0:.1f}s)")
if r.status_code != 200:
    raise SystemExit(1)

frames = 0
size = 0
with httpx.stream("GET", BASE + "/api/stream.mjpg", timeout=60) as s:
    buf = b""
    for chunk in s.iter_bytes():
        buf += chunk
        size += len(chunk)
        frames = buf.count(b"--frame")
        if frames >= 8:
            break

print(f"stream: {frames} frames, {size/1024:.0f} KB in {time.time()-t0:.1f}s")
print("status:", httpx.get(BASE + "/api/realtime/status", timeout=30).json())
print("stop:", httpx.post(BASE + "/api/realtime/stop", timeout=30).json())
