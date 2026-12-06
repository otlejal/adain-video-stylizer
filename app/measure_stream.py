"""Measure where a live camera frame spends its time, and who burns the CPU."""

import threading
import time

import httpx
import psutil

BASE = "http://127.0.0.1:7860"
cam = httpx.get(BASE + "/api/cameras", timeout=30).json()["cameras"][0]

W, H = 640, 480
httpx.post(BASE + "/api/realtime/stop", timeout=30)
time.sleep(0.5)
httpx.post(BASE + "/api/realtime/start", timeout=180, json={
    "camera": cam, "style": "brightkaleido", "alpha": 0.9, "width": W, "height": H,
}).raise_for_status()


def viewer():
    global client_frames
    try:
        with httpx.stream("GET", BASE + "/api/stream.mjpg", timeout=30) as s:
            for chunk in s.iter_bytes():
                client_frames += chunk.count(b"--frame")
    except Exception:
        pass


client_frames = 0


threading.Thread(target=viewer, daemon=True).start()


def cpu_by_process():
    rows = []
    for p in psutil.process_iter(["name", "cpu_percent"]):
        try:
            n = (p.info["name"] or "").lower()
            if n.startswith(("python", "ffmpeg")):
                rows.append((n, p.info["cpu_percent"]))
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    return rows


psutil.cpu_percent(interval=None)
for p in psutil.process_iter():
    try:
        p.cpu_percent(None)
    except Exception:
        pass

for i in range(4):
    time.sleep(2)
    before = client_frames
    time.sleep(2)
    st = httpx.get(BASE + "/api/realtime/status", timeout=30).json()
    t = st["timings"]
    print(f"t+{2*(i+1):2d}s  fps {st['fps']:5.1f}  client {client_frames - before:5.1f}/2s  "
          f"read {t['read']:5.1f}  prep {t['prep']:4.1f}  "
          f"fwd {t['forward']:5.1f}  post {t['post']:5.1f}  total {t['total']:5.1f} ms")

time.sleep(1)
print("\ncpu per process (percent of one core sum):")
for name, pct in sorted(cpu_by_process(), key=lambda r: -r[1])[:6]:
    print(f"  {name:10} {pct:6.1f}%")
print(f"system total: {psutil.cpu_percent(interval=None):.0f}%  cores: {psutil.cpu_count(logical=True)}")

httpx.post(BASE + "/api/realtime/stop", timeout=30)
