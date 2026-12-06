"""Render a short clip, then start the camera: the GPU lock must be free again."""

import time

import httpx

BASE = "http://127.0.0.1:7860"

print("health before:", httpx.get(BASE + "/api/health", timeout=30).json())

with open(r"C:\Users\otlejal\Documents\Проект по умолчанию\work\adain\app\outputs\testsrc.mp4", "rb") as fh:
    info = httpx.post(BASE + "/api/upload", timeout=120,
                      files={"file": ("testsrc.mp4", fh, "video/mp4")}).json()

r = httpx.post(BASE + "/api/render", timeout=60, json={
    "video_id": info["id"], "backend": "adain", "style": "brightkaleido",
    "width": 320, "height": 240, "batch": 4, "max_frames": 12,
})
print("render:", r.status_code, r.text[:80])
jid = r.json()["job_id"]
for _ in range(120):
    j = httpx.get(f"{BASE}/api/jobs/{jid}", timeout=30).json()
    if j["status"] != "running":
        print("render final:", j["status"])
        break
    time.sleep(1)

time.sleep(1)
print("health after:", httpx.get(BASE + "/api/health", timeout=30).json())

cam = httpx.get(BASE + "/api/cameras", timeout=30).json()["cameras"][0]
r = httpx.post(BASE + "/api/realtime/start", timeout=180, json={
    "camera": cam, "backend": "adain", "style": "brightkaleido", "width": 480, "height": 360,
})
print("camera:", r.status_code, r.text[:120])
if r.status_code == 200:
    time.sleep(3)
    print("status:", {k: v for k, v in httpx.get(BASE + "/api/realtime/status", timeout=30).json().items()
                      if k in ("running", "fps", "backend")})
httpx.post(BASE + "/api/realtime/stop", timeout=30)
