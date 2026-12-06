"""Local web UI for the AdaIN video stylizer.

The pipeline itself is untouched: a render is a subprocess of `adain_v4.py`, and its stdout is
parsed for progress. That keeps the GPU work out of the server process and the CLI usable.
"""

from __future__ import annotations

import io
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

import numpy as np
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image
from pydantic import BaseModel

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

# Per-frame work here is tiny (640x480 convs), so torch's intra-op thread pool only burns
# CPU spinning on barriers. One thread per op is faster here and leaves cores for ffmpeg.
os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("MKL_NUM_THREADS", "1")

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
    backend: str = "adain"
    style: str
    alpha: float = 0.9
    width: int = 0
    height: int = 0
    batch: int = 12
    crf: int = 20
    encoder: str = "auto"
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
        "--backend", req.backend,
        "--device", __import__("backends").device_info()["mode"],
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
    if job["status"] == "done" and job.get("out"):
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


class TrainRequest(BaseModel):
    style: str
    name: str
    content: str = "bundled"
    video_id: str | None = None
    steps: int = 1500
    batch: int = 2
    style_weight: float = 2000.0
    lr: float = 0.0001


_TRAIN_RE = re.compile(r"step\s+(\d+)/(\d+)\s+loss\s+([\d.]+)")


@app.post("/api/train")
def start_train(req: TrainRequest):
    if _render_lock.locked():
        raise HTTPException(409, "занято: дождитесь окончания рендера или обучения")

    style_path = STYLES / f"{req.style}.png"
    if not style_path.is_file():
        raise HTTPException(400, "нет такой картинки стиля")
    name = re.sub(r"[^A-Za-z0-9_-]+", "_", req.name).strip("_")
    if not name:
        raise HTTPException(400, "пустое имя модели")

    content_args: list[str]
    if req.content == "video":
        if not req.video_id:
            raise HTTPException(400, "выберите видео или встроенный набор")
        matches = list(UPLOADS.glob(f"{req.video_id}.*"))
        if not matches:
            raise HTTPException(404, "видео не найдено")
        content_args = ["--video", str(matches[0])]
    else:
        content_args = ["--content", str(ROOT / "assets" / "content")]

    job_id = uuid.uuid4().hex[:10]
    cmd = [
        sys.executable, str(ROOT / "train_faststyle.py"),
        "--style", str(style_path),
        "--name", name,
        "--steps", str(max(50, req.steps)),
        "--batch", str(max(1, req.batch)),
        "--style-weight", str(req.style_weight),
        "--lr", str(req.lr),
        "--device", __import__("backends").device_info()["mode"],
        *content_args,
    ]
    job = {
        "id": job_id, "kind": "train", "status": "running", "progress": 0,
        "model": name, "style": req.style, "step": 0, "total_steps": req.steps,
        "loss": None, "log": [], "started": time.time(), "finished": None, "error": None,
    }
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, bufsize=1)
    job["proc"] = proc
    with _jobs_lock:
        jobs[job_id] = job

    def reader() -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            line = line.rstrip("\n")
            if not line:
                continue
            job["log"].append(line)
            if len(job["log"]) > 400:
                del job["log"][:100]
            m = _TRAIN_RE.search(line)
            if m:
                job["step"] = int(m.group(1))
                job["total_steps"] = int(m.group(2))
                job["loss"] = float(m.group(3))
                job["progress"] = min(99, round(100 * job["step"] / max(1, job["total_steps"])))
        code = proc.wait()
        job["finished"] = time.time()
        if job["status"] == "cancelled":
            pass
        elif code == 0:
            job["status"] = "done"
            job["progress"] = 100
        else:
            job["status"] = "failed"
            job["error"] = f"exit code {code}"

    def run() -> None:
        _render_lock.acquire()
        try:
            reader()
        finally:
            _render_lock.release()

    threading.Thread(target=run, daemon=True).start()
    return {"job_id": job_id, "model": name}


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


@app.post("/api/shutdown")
def shutdown():
    """Quit the local app. The window can be reopened by running launcher.py again."""

    def die() -> None:
        time.sleep(0.4)
        os._exit(0)

    threading.Thread(target=die, daemon=True).start()
    return {"bye": True}


# в”Ђв”Ђ live camera в”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђ
# ffmpeg grabs the webcam over DirectShow, every frame goes through AdaIN and is encoded
# to JPEG once; that single JPEG is fanned out to /api/stream.mjpg subscribers.

_models: dict = {}


def get_models():
    if "vgg" not in _models:
        import torch

        torch.set_num_threads(1)
        torch.set_num_interop_threads(1)
        from adain_common import load_decoder, load_vgg

        device = torch.device("cuda") if torch.cuda.is_available() else torch.device("cpu")
        half = device.type == "cuda"
        _models["device"] = device
        _models["half"] = half
        _models["vgg"] = load_vgg(device, half)
        _models["decoder"] = load_decoder(device, half)
    return _models


class Realtime:
    def __init__(self) -> None:
        self.cond = threading.Condition()
        self.jpeg: bytes | None = None
        self.seq = 0
        self.running = False
        self.proc: subprocess.Popen | None = None
        self.error: str | None = None
        self.fps = 0.0
        self.width = 0
        self.height = 0
        self.proc_w = 0
        self.proc_h = 0
        self.half_process = False
        self.style: str | None = None
        self.camera: str | None = None
        self.stop = threading.Event()
        self.gen = 0
        self.dropped = 0
        # live knobs, read on every frame so changes apply without a restart
        self.cfg: dict = {"style": "brightkaleido", "alpha": 0.9, "quality": 80}
        self.stats: dict = {}
        # per-stage cost in milliseconds (exponential moving average)
        self.timings: dict = {"read": 0.0, "prep": 0.0, "forward": 0.0, "post": 0.0, "total": 0.0}


realtime = Realtime()


def _stop_realtime() -> None:
    realtime.stop.set()
    proc = realtime.proc
    realtime.proc = None
    if proc and proc.poll() is None:
        try:
            proc.kill()
        except Exception:
            pass
    with realtime.cond:
        realtime.running = False
        realtime.jpeg = None
        realtime.cond.notify_all()


@app.get("/api/cameras")
def cameras():
    out = subprocess.run(
        ["ffmpeg", "-hide_banner", "-list_devices", "true", "-f", "dshow", "-i", "dummy"],
        capture_output=True, text=True,
    )
    names = re.findall(r'"([^"]+)" \(video\)', out.stderr)
    return {"cameras": names}


@app.get("/api/backends")
def get_backends():
    import backends

    return {"backends": backends.catalogue(), "device": backends.device_info()}


@app.get("/api/device")
def get_device():
    import backends

    return backends.device_info()


class DeviceRequest(BaseModel):
    mode: str


@app.post("/api/device")
def set_device(req: DeviceRequest):
    import backends

    if _render_lock.locked():
        raise HTTPException(409, "занято: дождитесь окончания рендера или обучения")
    _stop_realtime()
    try:
        return backends.set_device_mode(req.mode)
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(400, str(exc))


def _sample_image() -> Path:
    """Neutral content image used to render model thumbnails."""
    return ROOT / "assets" / "sample.png"


@app.get("/api/model_preview/{backend}/{name}")
def model_preview(backend: str, name: str):
    import torch

    import backends

    out_path = OUTPUTS / f"preview_{backend}_{name}.png"
    if not out_path.is_file():
        b = backends.get_backend(backend)
        arr = np.asarray(Image.open(_sample_image()).convert("RGB"))
        x = torch.from_numpy(arr).permute(2, 0, 1).unsqueeze(0).float().div_(255.0)
        out = b.stylize(x, name, 1.0)[0]
        Image.fromarray(
            (out.cpu().permute(1, 2, 0).numpy() * 255).clip(0, 255).astype("uint8")
        ).save(out_path)
    return FileResponse(out_path, media_type="image/png")


class RealtimeRequest(BaseModel):
    camera: str
    backend: str = "adain"
    style: str = "brightkaleido"
    alpha: float = 0.9
    width: int = 640
    height: int = 480
    quality: int = 80
    fps: int = 30
    half_process: bool = False


@app.post("/api/realtime/start")
def realtime_start(req: RealtimeRequest):
    if _render_lock.locked():
        raise HTTPException(409, "идёт рендер файла, дождитесь окончания")

    _stop_realtime()

    width = -(-req.width // 8) * 8
    height = -(-req.height // 8) * 8
    # HD is GPU-bound, so optionally run the network at half size and upscale the result:
    # the stream keeps its resolution, the model sees a quarter of the pixels
    if req.half_process and (width, height) != (640, 480):
        proc_w = -(-(max(320, width // 2)) // 8) * 8
        proc_h = -(-(max(240, height // 2)) // 8) * 8
    else:
        proc_w, proc_h = width, height
    import backends

    backend = backends.get_backend(req.backend)
    available = [m.name for m in backend.models()]
    if req.style not in available:
        raise HTTPException(400, f"модель {req.style} недоступна для {req.backend}")

    def prep(arr: np.ndarray) -> "torch.Tensor":
        import torch as _torch

        return _torch.from_numpy(arr).permute(0, 3, 1, 2).float().div_(255.0)

    # warm up before the camera opens: cuDNN autotuning and the first CUDA kernels
    # would otherwise land on the first live frame and show as a black delay
    import torch

    backend.stylize(torch.zeros(1, 3, proc_h, proc_w), req.style, req.alpha)
    if backend.device.type == "cuda":
        torch.cuda.synchronize()

    proc = subprocess.Popen(
        ["ffmpeg", "-v", "error", "-fflags", "nobuffer", "-flags", "low_delay",
         "-f", "dshow", "-rtbufsize", "16M",
         # cap the capture rate: an uncapped 60 fps camera outruns the pipeline and the
         # backlog turns into growing lag instead of a lower frame rate
         "-framerate", str(max(1, req.fps)),
         "-i", f"video={req.camera}",
         "-vf", f"fps={max(1, req.fps)},scale={proc_w}:{proc_h}",
         "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=10**7,
    )

    realtime.stop = threading.Event()
    realtime.proc = proc
    realtime.running = True
    realtime.error = None
    realtime.width, realtime.height = width, height
    realtime.proc_w, realtime.proc_h = proc_w, proc_h
    realtime.half_process = bool(req.half_process)
    realtime.style, realtime.camera = req.style, req.camera
    realtime.fps = 0.0
    realtime.cfg = {"backend": req.backend, "style": req.style, "alpha": req.alpha, "quality": req.quality}

    frame_bytes = proc_w * proc_h * 3
    stop = realtime.stop
    realtime.gen += 1
    generation = realtime.gen
    history: list[float] = []

    def loop() -> None:
        ema = realtime.timings
        # The camera must never be throttled by our compute: a reader thread keeps only the
        # newest frame, so a slow GPU drops frames instead of building a lag queue.
        latest: dict = {"buf": None, "seq": 0}
        frame_ready = threading.Condition()
        dropped = {"n": 0}

        def reader() -> None:
            while not stop.is_set() and realtime.gen == generation:
                b = proc.stdout.read(frame_bytes) if proc.stdout else b""
                if len(b) < frame_bytes:
                    break
                with frame_ready:
                    if latest["buf"] is not None:
                        dropped["n"] += 1
                    latest["buf"] = b
                    latest["seq"] += 1
                    frame_ready.notify()

        threading.Thread(target=reader, daemon=True).start()

        def mark(key: str, value: float) -> None:
            ema[key] = value if ema[key] == 0.0 else ema[key] * 0.9 + value * 0.1

        try:
            seen = 0
            while not stop.is_set() and realtime.gen == generation:
                t0 = time.perf_counter()
                with frame_ready:
                    frame_ready.wait_for(
                        lambda: latest["seq"] != seen or stop.is_set()
                        or realtime.gen != generation,
                        timeout=2.0,
                    )
                    if stop.is_set() or realtime.gen != generation:
                        break
                    if latest["seq"] == seen:
                        continue
                    buf = latest["buf"]
                    latest["buf"] = None
                    seen = latest["seq"]
                t1 = time.perf_counter()
                realtime.dropped = dropped["n"]
                cfg = realtime.cfg
                alpha = cfg["alpha"]
                arr = np.frombuffer(buf, np.uint8).reshape(proc_h, proc_w, 3)
                x = prep(arr[None])
                t2 = time.perf_counter()
                out = backend.stylize(x, cfg["style"], alpha)[0]
                if (proc_w, proc_h) != (width, height):
                    # upscale on the GPU: a PIL resize of a 1080p frame costs ~20 ms,
                    # bilinear interpolation on the card is a couple of milliseconds
                    out = torch.nn.functional.interpolate(
                        out.unsqueeze(0), size=(height, width), mode="bilinear",
                        align_corners=False,
                    )[0]
                if backend.device.type == "cuda":
                    torch.cuda.synchronize()
                t3 = time.perf_counter()
                frame = (out.cpu().permute(1, 2, 0).numpy() * 255).round().astype(np.uint8)
                t4 = time.perf_counter()

                mark("read", (t1 - t0) * 1000)
                mark("prep", (t2 - t1) * 1000)
                mark("forward", (t3 - t2) * 1000)
                mark("post", (t4 - t3) * 1000)
                mark("total", (t4 - t0) * 1000)

                # hand the frame to the encoder thread; if it is still busy, drop this one
                try:
                    to_encode.put_nowait(frame)
                except queue.Full:
                    try:
                        to_encode.get_nowait()
                    except queue.Empty:
                        pass
                    try:
                        to_encode.put_nowait(frame)
                    except queue.Full:
                        pass
        except Exception as exc:  # noqa: BLE001
            realtime.error = str(exc)
        finally:
            with realtime.cond:
                if realtime.gen == generation:
                    realtime.running = False
                realtime.cond.notify_all()

    to_encode: queue.Queue = queue.Queue(maxsize=1)

    def encoder() -> None:
        while not stop.is_set() and realtime.gen == generation:
            try:
                frame = to_encode.get(timeout=0.5)
            except queue.Empty:
                continue
            buf2 = io.BytesIO()
            Image.fromarray(frame).save(buf2, format="JPEG", quality=realtime.cfg["quality"])
            now = time.time()
            history.append(now)
            if len(history) > 30:
                history.pop(0)
            if len(history) > 1:
                realtime.fps = (len(history) - 1) / (history[-1] - history[0])
            with realtime.cond:
                realtime.jpeg = buf2.getvalue()
                realtime.seq += 1
                realtime.cond.notify_all()

    threading.Thread(target=encoder, daemon=True).start()
    threading.Thread(target=loop, daemon=True).start()
    return {"running": True, "width": width, "height": height, "style": req.style}


@app.post("/api/realtime/stop")
def realtime_stop():
    _stop_realtime()
    return {"running": False}


class RealtimeUpdate(BaseModel):
    backend: str | None = None
    style: str | None = None
    alpha: float | None = None
    quality: int | None = None
    width: int | None = None
    height: int | None = None
    half_process: bool | None = None


@app.post("/api/realtime/update")
def realtime_update(req: RealtimeUpdate):
    """Apply settings live: style/alpha/quality take effect on the next frame, a size change
    restarts the capture, because the pipeline tensor shape is fixed per stream."""
    if not realtime.running:
        return {"running": False, "restarted": False}

    if req.style:
        realtime.cfg["style"] = req.style
    if req.alpha is not None:
        realtime.cfg["alpha"] = req.alpha
    if req.quality is not None:
        realtime.cfg["quality"] = req.quality

    new_w = req.width or realtime.width
    new_h = req.height or realtime.height
    new_half = realtime.half_process if req.half_process is None else bool(req.half_process)
    new_backend = req.backend or realtime.cfg.get("backend", "adain")
    if ((new_w, new_h) != (realtime.width, realtime.height)
            or new_half != realtime.half_process
            or new_backend != realtime.cfg.get("backend")):
        camera = realtime.camera
        realtime_start(RealtimeRequest(
            camera=camera,
            backend=new_backend,
            style=realtime.cfg["style"],
            alpha=realtime.cfg["alpha"],
            width=new_w,
            height=new_h,
            quality=realtime.cfg["quality"],
            half_process=new_half,
        ))
        return {"running": True, "restarted": True}

    return {"running": True, "restarted": False}


@app.get("/api/realtime/status")
def realtime_status():
    return {
        "running": realtime.running,
        "fps": round(realtime.fps, 1),
        "width": realtime.width,
        "height": realtime.height,
        "process_width": realtime.proc_w,
        "process_height": realtime.proc_h,
        "style": realtime.cfg.get("style"),
        "backend": realtime.cfg.get("backend"),
        "alpha": realtime.cfg.get("alpha"),
        "quality": realtime.cfg.get("quality"),
        "camera": realtime.camera,
        "error": realtime.error,
        "stream": "/api/stream.mjpg",
        "dropped": realtime.dropped,
        "timings": {k: round(v, 2) for k, v in realtime.timings.items()},
    }


@app.get("/api/stream.mjpg")
def stream():
    def generate():
        last = -1
        while True:
            with realtime.cond:
                realtime.cond.wait_for(
                    lambda: realtime.seq != last or not realtime.running, timeout=2.0
                )
                if not realtime.running:
                    break
                if realtime.jpeg is None:
                    # camera just started: keep the connection open until the first frame
                    continue
                data = realtime.jpeg
                last = realtime.seq
            yield (
                b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                + str(len(data)).encode()
                + b"\r\n\r\n"
                + data
                + b"\r\n"
            )

    return StreamingResponse(
        generate(),
        media_type="multipart/x-mixed-replace; boundary=frame",
        headers={"Cache-Control": "no-store, no-cache, must-revalidate", "Pragma": "no-cache"},
    )


app.mount("/", StaticFiles(directory=str(HERE / "static"), html=True), name="static")
