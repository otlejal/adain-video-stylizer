"""Train a model through the API and confirm it appears as a faststyle model."""

import pathlib
import time

import httpx

BASE = "http://127.0.0.1:7860"
VIDEO = pathlib.Path(r"C:\Users\otlejal\Documents\Проект по умолчанию\work\adain\app\outputs\testsrc.mp4")

with VIDEO.open("rb") as fh:
    info = httpx.post(BASE + "/api/upload", timeout=120,
                      files={"file": (VIDEO.name, fh, "video/mp4")}).json()
print("uploaded:", info["width"], info["height"], info["frames"], "frames")

r = httpx.post(BASE + "/api/train", timeout=60, json={
    "video_id": info["id"], "style": "brightkaleido", "name": "api_test", "steps": 150,
})
print("train start:", r.status_code, r.text[:120])
if r.status_code != 200:
    raise SystemExit(1)
job_id = r.json()["job_id"]

deadline = time.time() + 300
last = None
while time.time() < deadline:
    job = httpx.get(f"{BASE}/api/jobs/{job_id}", timeout=30).json()
    snap = (job["status"], job.get("step"))
    if snap != last:
        print(f"  {job['status']} step {job.get('step')}/{job.get('total_steps')} "
              f"loss {job.get('loss')} progress {job['progress']}%")
        last = snap
    if job["status"] != "running":
        break
    time.sleep(2)

print("final:", job["status"], job.get("error"))
cats = httpx.get(BASE + "/api/backends", timeout=30).json()["backends"]
fast = next(b for b in cats if b["id"] == "faststyle")
print("faststyle models:", fast["models"])
print("model present:", "api_test" in fast["models"])
