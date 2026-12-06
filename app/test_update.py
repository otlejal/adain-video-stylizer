"""Verify that camera settings apply live, and that a size change restarts the capture."""

import time

import httpx

BASE = "http://127.0.0.1:7860"
cam = httpx.get(BASE + "/api/cameras", timeout=30).json()["cameras"][0]


def frames(n=4, timeout=25):
    count, buf = 0, b""
    with httpx.stream("GET", BASE + "/api/stream.mjpg", timeout=timeout) as s:
        for chunk in s.iter_bytes():
            buf += chunk
            count = buf.count(b"--frame")
            if count >= n:
                break
    return count


httpx.post(BASE + "/api/realtime/stop", timeout=30)
time.sleep(0.5)
httpx.post(BASE + "/api/realtime/start", timeout=180, json={
    "camera": cam, "style": "brightkaleido", "alpha": 0.9, "width": 480, "height": 360,
}).raise_for_status()

print("initial frames:", frames())
print("status:", {k: v for k, v in httpx.get(BASE + "/api/realtime/status").json().items()
                  if k in ("running", "style", "alpha", "quality", "width", "height")})

r = httpx.post(BASE + "/api/realtime/update", timeout=60, json={
    "style": "liquid", "alpha": 0.5, "quality": 70,
}).json()
print("live update:", r)
print("status now:", {k: v for k, v in httpx.get(BASE + "/api/realtime/status").json().items()
                      if k in ("style", "alpha", "quality", "fps")})
print("frames after live change:", frames())

r = httpx.post(BASE + "/api/realtime/update", timeout=180, json={
    "width": 640, "height": 480,
}).json()
print("size update:", r)
time.sleep(1)
st = httpx.get(BASE + "/api/realtime/status").json()
print("status now:", {k: st[k] for k in ("width", "height", "style", "alpha")})
print("frames after restart:", frames())

httpx.post(BASE + "/api/realtime/stop", timeout=30)
