"""What do the higher camera resolutions actually deliver?"""

import threading
import time

import httpx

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

for w, h in [(960, 720), (1280, 720), (1600, 900), (1920, 1080)]:
    httpx.post(BASE + "/api/realtime/stop", timeout=30)
    time.sleep(0.5)
    try:
        httpx.post(BASE + "/api/realtime/start", timeout=180, json={
            "camera": cam, "style": "brightkaleido", "alpha": 0.9,
            "width": w, "height": h, "quality": 80,
        }).raise_for_status()
    except httpx.HTTPStatusError as exc:
        print(f"{w}x{h}: start failed {exc.response.status_code} {exc.response.text[:80]}")
        continue

    time.sleep(8)
    before = frames
    t0 = time.time()
    time.sleep(4)
    delivered = (frames - before) / (time.time() - t0)

    st = httpx.get(BASE + "/api/realtime/status", timeout=30).json()
    t = st["timings"]
    print(f"{w}x{h}: {delivered:5.1f} fps  fwd {t['forward']:5.1f}  post {t['post']:4.1f}  "
          f"total {t['total']:5.1f} ms  dropped {st.get('dropped', 0)}")

stop_viewer.set()
httpx.post(BASE + "/api/realtime/stop", timeout=30)
