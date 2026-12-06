"""Camera pipeline cost per resolution: one long-lived viewer, measured in deltas."""

import threading
import time

import httpx
import psutil

BASE = "http://127.0.0.1:7860"
cam = httpx.get(BASE + "/api/cameras", timeout=30).json()["cameras"][0]

frames = 0
stop_viewer = threading.Event()


def viewer():
    global frames
    while not stop_viewer.is_set():
        try:
            with httpx.stream("GET", BASE + "/api/stream.mjpg", timeout=20) as s:
                for chunk in s.iter_bytes():
                    frames += chunk.count(b"--frame")
                    if stop_viewer.is_set():
                        return
        except Exception:
            time.sleep(0.5)


threading.Thread(target=viewer, daemon=True).start()
server_pid = None
for p in psutil.process_iter(["name", "cmdline"]):
    if "launcher.py" in " ".join(p.info["cmdline"] or []):
        server_pid = p.pid
        break
proc = psutil.Process(server_pid) if server_pid else None

for w, h in [(480, 360), (640, 480), (960, 720)]:
    httpx.post(BASE + "/api/realtime/stop", timeout=30)
    time.sleep(0.5)
    httpx.post(BASE + "/api/realtime/start", timeout=180, json={
        "camera": cam, "style": "brightkaleido", "alpha": 0.9, "width": w, "height": h,
    }).raise_for_status()

    time.sleep(7)  # drain the start-up burst
    if proc:
        proc.cpu_percent(None)
    before = frames
    t0 = time.time()
    time.sleep(4)
    delivered = (frames - before) / (time.time() - t0)
    cpu = proc.cpu_percent(None) if proc else 0.0

    st = httpx.get(BASE + "/api/realtime/status", timeout=30).json()
    t = st["timings"]
    verdict = "keep up" if delivered >= 27 else "FALLING BEHIND"
    print(f"{w}x{h}: {delivered:4.1f} fps  dropped {st.get('dropped', 0):3d}  "
          f"read {t['read']:5.1f} fwd {t['forward']:5.1f} post {t['post']:4.1f} "
          f"total {t['total']:5.1f} ms -> {verdict}")

stop_viewer.set()
httpx.post(BASE + "/api/realtime/stop", timeout=30)
