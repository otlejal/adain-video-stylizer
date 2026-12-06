"""Fast AdaIN video stylization: fp16, raw ffmpeg pipes, overlapped reads and writes.

Frames go from ffmpeg straight into GPU memory and back into a second ffmpeg process, so no
intermediate image files are written. One style reference drives every frame, which keeps the
palette identical across the clip: no per-frame flicker.
"""

from __future__ import annotations

import argparse
import gc
import pathlib
import queue
import subprocess
import threading
import time
import warnings

import numpy as np
import torch
from PIL import Image

from adain_common import ROOT
from backends import get_backend

warnings.filterwarnings("ignore", message="The given NumPy array is not writable")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--source", required=True, help="input video")
    ap.add_argument("--out", required=True, help="output mp4")
    ap.add_argument("--style", default="brightkaleido", help="reference name in styles/")
    ap.add_argument("--alpha", type=float, default=0.9, help="0 = source, 1 = style only")
    ap.add_argument("--width", type=int, default=1080)
    ap.add_argument("--height", type=int, default=1440)
    ap.add_argument("--batch", type=int, default=12, help="frames per GPU pass")
    ap.add_argument("--read-frames", type=int, default=16, help="frames per pipe read")
    ap.add_argument("--crf", type=int, default=20)
    ap.add_argument("--fps", default=None, help="output fps; default = source")
    ap.add_argument("--max-frames", type=int, default=0, help="0 = all")
    ap.add_argument("--encoder", default="auto", choices=["auto", "nvenc", "libx264"])
    ap.add_argument("--device", default="auto", choices=["auto", "cuda", "cpu"],
                    help="compute device; cpu works without an NVIDIA card, just far slower")
    ap.add_argument("--backend", default="adain", help="style backend, see backends.py")
    args = ap.parse_args()

    import backends
    from adain_common import pick_encoder

    backends.set_device_mode(args.device)
    backend = backends.get_backend(args.backend)
    encoder = pick_encoder(args.encoder)
    available = [m.name for m in backend.models()]
    if args.style not in available:
        raise SystemExit(f"model {args.style!r} not available for {args.backend}; pick from {available}")
    if backend.device.type == "cpu":
        print("running on CPU: expect tens of times slower than a GPU", flush=True)

    W, H = args.width, args.height
    # VGG pools with ceil(), so the decoder restores ceil(size/8)*8 pixels.
    out_w, out_h = -(-W // 8) * 8, -(-H // 8) * 8
    frame_bytes = W * H * 3
    torch.backends.cudnn.benchmark = True

    def prep(arr: np.ndarray) -> torch.Tensor:
        return torch.from_numpy(arr).permute(0, 3, 1, 2).float().div_(255.0)

    # warm up so the first real frame is not the one paying for cuDNN autotuning
    backend.stylize(torch.zeros(1, 3, H, W), args.style, args.alpha)

    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height,r_frame_rate", "-of", "csv=p=0", args.source],
        capture_output=True, text=True,
    )
    parts = [p for p in probe.stdout.strip().split(",") if p]
    if len(parts) < 3:
        raise SystemExit(f"cannot probe {args.source}: {probe.stderr.strip()}")
    sw, sh = int(parts[0]), int(parts[1])
    fps = args.fps or parts[2]

    filters = [] if (sw, sh) == (W, H) else ["-vf", f"scale={W}:{H}:flags=lanczos"]

    reader = subprocess.Popen(
        ["ffmpeg", "-v", "error", "-i", args.source, *filters,
         "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        stdout=subprocess.PIPE, bufsize=10**8,
    )

    if encoder == "nvenc":
        enc_args = ["-c:v", "h264_nvenc", "-preset", "p4", "-tune", "hq",
                    "-rc", "vbr", "-cq", str(args.crf), "-b:v", "0"]
    else:
        enc_args = ["-c:v", "libx264", "-crf", str(args.crf), "-preset", "medium"]

    writer = subprocess.Popen(
        ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
         "-s", f"{out_w}x{out_h}", "-r", fps, "-i", "-",
         "-i", args.source, "-map", "0:v:0", "-map", "1:a:0",
         *enc_args, "-pix_fmt", "yuv420p", "-c:a", "copy", "-shortest", args.out],
        stdin=subprocess.PIPE, bufsize=10**8,
    )

    q_in: queue.Queue = queue.Queue(maxsize=4)
    q_out: queue.Queue = queue.Queue(maxsize=4)
    stop = threading.Event()

    def read_loop() -> None:
        carry = b""
        while not stop.is_set():
            chunk = reader.stdout.read(frame_bytes * args.read_frames)
            if not chunk:
                break
            carry += chunk
            whole = len(carry) // frame_bytes
            if whole:
                q_in.put((carry[: whole * frame_bytes], whole))
                carry = carry[whole * frame_bytes :]
        if carry:
            q_in.put((carry, len(carry) // frame_bytes))
        q_in.put(None)

    def write_loop() -> None:
        while True:
            item = q_out.get()
            if item is None:
                break
            writer.stdin.write(item)

    threading.Thread(target=read_loop, daemon=True).start()
    writer_thread = threading.Thread(target=write_loop, daemon=True)
    writer_thread.start()

    done = 0
    pend = b""
    batch = args.batch
    limit = args.max_frames or 10**9
    t0 = time.time()

    def process(arr: np.ndarray) -> None:
        nonlocal batch, done
        while True:
            try:
                out = backend.stylize(prep(arr), args.style, args.alpha)
                break
            except torch.cuda.OutOfMemoryError:
                gc.collect()
                torch.cuda.empty_cache()
                batch //= 2
                if batch < 1:
                    raise
                arr = arr[:batch]
                print(f"out of memory, retrying with batch {batch}", flush=True)
        q_out.put((out * 255).round().byte().permute(0, 2, 3, 1).contiguous().cpu().numpy().tobytes())
        done += len(out)
        if done % 480 < len(out):
            elapsed = time.time() - t0
            print(f"{done}  {done / elapsed:.1f} fps  {elapsed:.0f}s", flush=True)

    def drain(chunk: bytes, total: int) -> None:
        for start in range(0, total, batch):
            n = min(batch, total - start)
            arr = np.frombuffer(chunk, np.uint8, count=n * frame_bytes,
                                offset=start * frame_bytes).reshape(n, H, W, 3)
            process(arr)

    while True:
        item = q_in.get()
        if item is None:
            break
        data, _count = item
        pend += data
        ready = len(pend) // frame_bytes
        if ready < batch:
            continue
        take = ready - (ready % batch)
        take = min(take, limit - done)
        if take <= 0:
            break
        drain(pend[: take * frame_bytes], take)
        pend = pend[take * frame_bytes :]
        if done >= limit:
            break

    leftover = len(pend) // frame_bytes
    if leftover and done < limit:
        drain(pend[: leftover * frame_bytes], leftover)

    stop.set()
    q_out.put(None)
    writer_thread.join()
    try:
        writer.stdin.close()
    except Exception:
        pass
    writer.wait()
    reader.kill()

    elapsed = time.time() - t0
    print(f"done {done} frames in {elapsed:.1f}s = {done / elapsed:.1f} fps -> {out_w}x{out_h}")


if __name__ == "__main__":
    main()
