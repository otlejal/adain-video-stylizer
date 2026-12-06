"""Check the backend switching end to end: previews, camera and file render."""

import pathlib
import time

import httpx

BASE = "http://127.0.0.1:7860"
OUT = pathlib.Path(r"C:\Users\otlejal\Documents\Проект по умолчанию\work\adain\app\outputs")

cats = httpx.get(BASE + "/api/backends", timeout=30).json()["backends"]
print("backends:", [(b["id"], len(b["models"])) for b in cats])

for backend in cats:
    name = backend["models"][0]
    t0 = time.time()
    r = httpx.get(f"{BASE}/api/model_preview/{backend['id']}/{name}", timeout=120)
    print(f"preview {backend['id']}/{name}: {r.status_code} {len(r.content)//1024} KB "
          f"in {time.time()-t0:.1f}s")

cam = httpx.get(BASE + "/api/cameras", timeout=30).json()["cameras"][0]
httpx.post(BASE + "/api/realtime/stop", timeout=30)
time.sleep(0.5)
r = httpx.post(BASE + "/api/realtime/start", timeout=180, json={
    "camera": cam, "backend": "faststyle", "style": "udnie",
    "alpha": 0.9, "width": 640, "height": 480,
})
print("camera faststyle:", r.status_code, r.text[:120])
if r.status_code == 200:
    time.sleep(8)
    st = httpx.get(BASE + "/api/realtime/status", timeout=30).json()
    print("status:", {k: st[k] for k in ("running", "fps", "backend", "style", "width", "height")})
httpx.post(BASE + "/api/realtime/stop", timeout=30)
