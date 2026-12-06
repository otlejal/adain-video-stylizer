"""One request that changes both size and look: the restart must keep the requested values."""

import time

import httpx

BASE = "http://127.0.0.1:7860"
cam = httpx.get(BASE + "/api/cameras", timeout=30).json()["cameras"][0]

httpx.post(BASE + "/api/realtime/stop", timeout=30)
time.sleep(0.5)
httpx.post(BASE + "/api/realtime/start", timeout=180, json={
    "camera": cam, "style": "brightkaleido", "alpha": 0.9, "width": 480, "height": 360,
}).raise_for_status()

r = httpx.post(BASE + "/api/realtime/update", timeout=180, json={
    "width": 640, "height": 480, "style": "liquid", "alpha": 0.4, "quality": 75,
}).json()
print("update:", r)

time.sleep(1.5)
st = httpx.get(BASE + "/api/realtime/status", timeout=30).json()
picked = {k: st[k] for k in ("width", "height", "style", "alpha", "quality", "running")}
print("status:", picked)

ok = picked["style"] == "liquid" and abs(picked["alpha"] - 0.4) < 1e-6 and picked["width"] == 640
print("PASS" if ok else "FAIL")

httpx.post(BASE + "/api/realtime/stop", timeout=30)
