"""CPU render through the server: does it now use several cores?"""

import time

import httpx
import psutil

BASE = "http://127.0.0.1:7860"
proc = None
for p in psutil.process_iter(["name", "cmdline"]):
    if "launcher.py" in " ".join(p.info["cmdline"] or []):
        proc = psutil.Process(p.pid)
        break

print("device:", httpx.post(BASE + "/api/device", json={"mode": "cpu"}, timeout=60).json())

with open(r"C:\Users\otlejal\Documents\Проект по умолчанию\work\adain\app\outputs\testsrc.mp4", "rb") as fh:
    info = httpx.post(BASE + "/api/upload", timeout=120,
                      files={"file": ("t.mp4", fh, "video/mp4")}).json()

r = httpx.post(BASE + "/api/render", timeout=60, json={
    "video_id": info["id"], "backend": "adain", "style": "brightkaleido",
    "width": 480, "height": 360, "batch": 1, "max_frames": 10,
})
jid = r.json()["job_id"]
if proc:
    proc.cpu_percent(None)
time.sleep(1)
for _ in range(300):
    j = httpx.get(f"{BASE}/api/jobs/{jid}", timeout=30).json()
    if j["status"] != "running":
        break
    time.sleep(1)

cpu = proc.cpu_percent(None) if proc else 0
print("render:", j["status"], "| server cpu during render:", f"{cpu:.0f}%")
print("log tail:", [l for l in j["log"] if "fps" in l][-1:])
print("restore:", httpx.post(BASE + "/api/device", json={"mode": "auto"}, timeout=60).json()["resolved"])
