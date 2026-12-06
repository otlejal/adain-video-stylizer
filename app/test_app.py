"""End-to-end smoke test of the web UI backend (no browser involved)."""

import json
import pathlib
import subprocess
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from fastapi.testclient import TestClient

import server

SOURCE = pathlib.Path(r"C:\Users\otlejal\Documents\Проект по умолчанию\work\den.mp4")
if not SOURCE.is_file():
    SOURCE = pathlib.Path(__file__).resolve().parent / "outputs" / "testsrc.mp4"
    SOURCE.parent.mkdir(parents=True, exist_ok=True)
    if not SOURCE.is_file():
        print("generating a synthetic test clip...")
        subprocess.run([
            "ffmpeg", "-v", "error", "-y",
            "-f", "lavfi", "-i", "testsrc2=size=540x720:rate=30:duration=3",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(SOURCE),
        ], check=True)

client = TestClient(server.app)


def show(label, value):
    print(f"{label:28} {value}")


r = client.get("/api/health")
show("health", f"{r.status_code} {r.json()}")

r = client.get("/")
show("index.html", f"{r.status_code} {len(r.content)} bytes")

r = client.get("/api/styles")
styles = r.json()["styles"]
show("styles", f"{r.status_code} {[s['name'] for s in styles]}")

r = client.get(f"/api/styles/{styles[0]['file']}")
show("style image", f"{r.status_code} {r.headers.get('content-type')} {len(r.content)}b")

with SOURCE.open("rb") as fh:
    r = client.post("/api/upload", files={"file": (SOURCE.name, fh, "video/mp4")})
info = r.json()
show("upload", f"{r.status_code} {info['width']}x{info['height']} {info['fps']}fps {info['frames']}fr")

r = client.post("/api/render", json={
    "video_id": info["id"],
    "style": styles[0]["name"],
    "alpha": 0.9,
    "width": 540,
    "height": 720,
    "batch": 8,
    "crf": 22,
    "encoder": "nvenc",
    "max_frames": 18,
})
show("render start", f"{r.status_code} {r.text[:120]}")
job_id = r.json()["job_id"]

deadline = time.time() + 300
last = None
while time.time() < deadline:
    job = client.get(f"/api/jobs/{job_id}").json()
    snap = (job["status"], job["done_frames"])
    if snap != last:
        show("job", f"{job['status']} {job['done_frames']}/{job['total_frames']} {job['fps']}fps")
        last = snap
    if job["status"] != "running":
        break
    time.sleep(1)

show("final status", job["status"])
if job["status"] == "done":
    r = client.get(job["output_url"])
    show("output", f"{r.status_code} {len(r.content)} bytes")
    show("log tail", job["log"][-3:])
else:
    show("error", job.get("error"))
    show("log", json.dumps(job["log"][-10:], ensure_ascii=False, indent=1))
    sys.exit(1)
