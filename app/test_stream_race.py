"""Reproduce the browser race: connect to the MJPEG stream the instant start returns."""

import time

import httpx

BASE = "http://127.0.0.1:7860"
cam = httpx.get(BASE + "/api/cameras", timeout=30).json()["cameras"][0]

httpx.post(BASE + "/api/realtime/stop", timeout=30)
time.sleep(0.5)

t0 = time.time()
httpx.post(BASE + "/api/realtime/start", timeout=180, json={
    "camera": cam, "style": "brightkaleido", "alpha": 0.9,
    "width": 480, "height": 360, "quality": 80,
}).raise_for_status()
print(f"start returned in {time.time()-t0:.2f}s")

# connect as fast as possible, exactly like <img src=...> would
first = None
frames = 0
buf = b""
with httpx.stream("GET", BASE + "/api/stream.mjpg", timeout=20) as s:
    for chunk in s.iter_bytes():
        if first is None:
            first = time.time() - t0
        buf += chunk
        frames = buf.count(b"--frame")
        if frames >= 10 or time.time() - t0 > 10:
            break

print(f"first byte after {first:.2f}s, {frames} frames received")

# a second viewer must also work while the first is still open
frames2 = 0
buf2 = b""
with httpx.stream("GET", BASE + "/api/stream.mjpg", timeout=20) as s:
    for chunk in s.iter_bytes():
        buf2 += chunk
        frames2 = buf2.count(b"--frame")
        if frames2 >= 4:
            break
print(f"second viewer: {frames2} frames")

httpx.post(BASE + "/api/realtime/stop", timeout=30)
print("ok" if frames >= 10 and frames2 >= 4 else "FAILED")
