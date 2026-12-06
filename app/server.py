"""Local web UI for the AdaIN video stylizer.

The pipeline itself is untouched: a render is a subprocess of `adain_v4.py`, and its stdout is
parsed for progress. That keeps the GPU work out of the server process and the CLI usable.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
STYLES = ROOT / "styles"
PIPELINE = ROOT / "adain_v4.py"
UPLOADS = HERE / "uploads"
OUTPUTS = HERE / "outputs"
PORT = 7860

UPLOADS.mkdir(parents=True, exist_ok=True)
OUTPUTS.mkdir(parents=True, exist_ok=True)

app = FastAPI(title="AdaIN video stylizer")

_PROGRESS_RE = re.compile(r"^\s*(\d+)\s+([\d.]+)\s+fps")
_DONE_RE = re.compile(r"done\s+(\d+)\s+frames\s+in\s+([\d.]+)s")

jobs: dict[str, dict] = {}
_jobs_lock = threading.Lock()
_render_lock = threading.Lock()


def probe(path: Path) -> dict:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries",
         "stream=codec_type,width,height,r_frame_rate,nb_frames",
         "-show_entries", "format=duration,size",
         "-of", "json", str(path)],
        capture_output=True, text=True,
    )
    if out.returncode != 0:
        raise HTTPException(400, f"ffprobe failed: {out.stderr.strip()[:300]}")
    data = json.loads(out.stdout or "{}")
    video = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), None)
    if not video:
        raise HTTPException(400, "no video stream")
    has_audio = any(s.get("codec_type") == "audio" for s in data.get("streams", []))
    rate = video.get("r_frame_rate", "25/1")
    try:
        num, den = rate.split("/")
        fps = float(num) / float(den or 1)
    except Exception:
        fps = 25.0
    duration = float(data.get("format", {}).get("duration") or 0)
    return {
        "width": int(video.get("width", 0)),
        "height": int(video.get("height", 0)),
        "fps": round(fps, 3),
        "frames": int(video.get("nb_frames") or 0) or int(round(duration * fps)),
        "duration": round(duration, 2),
        "audio": has_audio,
        "size": int(data.get("format", {}).get("size") or 0),
    }


def list_styles() -> list[dict]:
    items = []
    for p in sorted(STYLES.glob("*.png")) + sorted(STYLES.glob("*.jpg")):
        items.append({"name": p.stem, "file": p.name, "url": f"/api/styles/{p.name}"})
    return items


def _reader(job_id: str) -> None:
    job = jobs[job_id]
    proc: subprocess.Popen = job["proc"]
    assert proc.stdout is not None
    for line in proc.stdout:
        line = line.rstrip("\n")
        if not line:
            continue
        job["log"].append(line)
        if len(job["log"]) > 400:
            del job["log"][:100]
        m = _PROGRESS_RE.match(line)
        if m:
            job["done_frames"] = int(m.group(1))
            job["fps"] = float(m.group(2))
            total = job.get("total_frames") or 0
            if job["fps"] > 0 and total > job["done_frames"]:
                job["eta"] = round((total - job["done_frames"]) / job["fps"])
            if total:
                job["progress"] = min(99, round(100 * job["done_frames"] / total))
        d = _DONE_RE.search(line)
        if d:
            job["done_frames"] = int(d.group(1))
            job["progress"] = 100
            job["eta"] = 0
    code = proc.wait()
    job["finished"] = time.time()
    if job["status"] == "cancelled":
        pass
    elif code == 0 and Path(job["out"]).is_file():
        job["status"] = "done"
        job["progress"] = 100
    else:
        job["status"] = "failed"
        job["error"] = f"exit code {code}"
    with _render_lock:
        pass


@app.get("/api/styles")
def get_styles():
    return {"styles": list_styles()}


@app.get("/api/styles/{filename}")
def get_style_file(filename: str):
    path = (STYLES / filename).resolve()
    if path.parent != STYLES.resolve() or not path.is_file():
        raise HTTPException(404, "not found")
    return FileResponse(path, media_type="image/png")


@app.post("/api/styles")
async def add_style(file: UploadFile = File(...)):
    suffix = Path(file.filename or "style.png").suffix.lower()
    if suffix not in (".png", ".jpg", ".jpeg", ".webp"):
        raise HTTPException(400, "only png/jpg/webp")
    stem = re.sub(r"[^A-Za-z0-9_-]+", "_", Path(file.filename or "style").stem).strip("_") or "style"
    target = STYLES / f"{stem}{suffix}"
    if suffix != ".png":
        # normalise to png so the pipeline always sees one format
        tmp = STYLES / f".{stem}{suffix}"
        with tmp.open("wb") as fh:
            shutil.copyfileobj(file.file, fh)
        from PIL import Image as PILImage
        PILImage.open(tmp).convert("RGB").save(target.with_suffix(".png"))
        tmp.unlink()
        target = target.with_suffix(".png")
    else:
        with target.open("wb") as fh:
            shutil.copyfileobj(file.file, fh)
    return {"name": target.stem, "file": target.name}


@app.delete("/api/styles/{name}")
def delete_style(name: str):
    for ext in (".png", ".jpg", ".jpeg", ".webp"):
        p = STYLES / f"{name}{ext}"
        if p.is_file():
            p.unlink()
            return {"deleted": name}
    raise HTTPException(404, "not found")


@app.post("/api/upload")
async def upload_video(file: UploadFile = File(...)):
    suffix = Path(file.filename or "video.mp4").suffix.lower() or ".mp4"
    vid = uuid.uuid4().hex[:12]
    target = UPLOADS / f"{vid}{suffix}"
    with target.open("wb") as fh:
        shutil.copyfileobj(file.file, fh, length=1024 * 1024)
    info = probe(target)
    info.update({"id": vid, "name": file.filename, "path": str(target)})
    return info


class RenderRequest(BaseModel):
    video_id: str
    style: str
    alpha: float = 0.9
    width: int = 0
    height: int = 0
    batch: int = 12
    crf: int = 20
    encoder: str = "nvenc"
    max_frames: int = 0


@app.post("/api/render")
def start_render(req: RenderRequest):
    if _render_lock.locked():
        raise HTTPException(409, "another render is running")
    matches = list(UPLOADS.glob(f"{req.video_id}.*"))
    if not matches:
        raise HTTPException(404, "video not found")
    source = matches[0]
    info = probe(source)

    width = req.width or max(8, (info["width"] // 8) * 8)
    height = req.height or max(8, (info["height"] // 8) * 8)

    job_id = uuid.uuid4().hex[:10]
    out = OUTPUTS / f"{Path(req.video_id).stem}_{req.style}_{job_id}.mp4"

    cmd = [
        sys.executable, str(PIPELINE),
        "--source", str(source),
        "--out", str(out),
        "--style", req.style,
        "--alpha", str(req.alpha),
        "--width", str(width),
        "--height", str(height),
        "--batch", str(req.batch),
        "--crf", str(req.crf),
        "--encoder", req.encoder,
    ]
    if req.max_frames:
        cmd += ["--max-frames", str(req.max_frames)]

    total = req.max_frames or info["frames"]
    job = {
        "id": job_id, "status": "running", "progress": 0, "fps": 0.0, "eta": None,
        "done_frames": 0, "total_frames": total, "log": [], "out": str(out),
        "started": time.time(), "finished": None, "error": None,
        "width": width, "height": height, "style": req.style, "source_name": info.get("name"),
    }
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, bufsize=1)
    job["proc"] = proc
    with _jobs_lock:
        jobs[job_id] = job

    def run():
        _render_lock.acquire()
        try:
            _reader(job_id)
        finally:
            _render_lock.release()

    threading.Thread(target=run, daemon=True).start()
    return {"job_id": job_id, "total_frames": total}


@app.get("/api/jobs/{job_id}")
def job_state(job_id: str):
    job = jobs.get(job_id)
    if not job:
        raise HTTPException(404, "unknown job")
    payload = {k: v for k, v in job.items() if k != "proc"}
    payload["log"] = job["log"][-40:]
    if job["status"] == "done":
        payload["output_url"] = f"/api/output/{job_id}"
    return payload


@app.post("/api/jobs/{job_id}/cancel")
def cancel(job_id: str):
    job = jobs.get(job_id)
    if not job:
        raise HTTPException(404, "unknown job")
    if job["status"] == "running":
        job["status"] = "cancelled"
        try:
            job["proc"].terminate()
        except Exception:
            pass
    return {"status": job["status"]}


@app.get("/api/output/{job_id}")
def output(job_id: str):
    job = jobs.get(job_id)
    if not job or not Path(job["out"]).is_file():
        raise HTTPException(404, "not ready")
    return FileResponse(job["out"], media_type="video/mp4", filename=Path(job["out"]).name)


@app.post("/api/reveal")
def reveal(payload: dict):
    job = jobs.get(payload.get("job_id", ""))
    if not job:
        raise HTTPException(404, "unknown job")
    folder = Path(job["out"]).parent
    if sys.platform == "win32":
        os.startfile(folder)  # noqa: S606
    return {"opened": str(folder)}


@app.get("/api/health")
def health():
    busy = _render_lock.locked()
    return {"ok": True, "busy": busy, "styles": len(list_styles())}


app.mount("/", StaticFiles(directory=str(HERE / "static"), html=True), name="static")
