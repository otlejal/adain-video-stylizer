"""Speed and sanity check for each backend on a real frame."""

import pathlib
import subprocess
import time

import torch
from PIL import Image

import backends

OUT = pathlib.Path(r"C:\Users\otlejal\Documents\Проект по умолчанию\work\adain\app\outputs")
OUT.mkdir(parents=True, exist_ok=True)

FRAME = OUT / "bench_frame.png"
if not FRAME.is_file():
    subprocess.run([
        "ffmpeg", "-v", "error", "-y", "-f", "lavfi",
        "-i", "testsrc2=size=640x480:rate=1", "-frames:v", "1", str(FRAME),
    ], check=True)

img = torch.from_numpy(
    __import__("numpy").asarray(Image.open(FRAME).convert("RGB"))
).permute(2, 0, 1).unsqueeze(0).float().div_(255.0)

for entry in backends.catalogue():
    name = entry["id"]
    backend = backends.get_backend(name)
    model = entry["models"][0]
    backend.stylize(img, model, 0.9)  # warm up / compile
    t0 = time.perf_counter()
    for _ in range(20):
        out = backend.stylize(img, model, 0.9)
    if torch.cuda.is_available():
        torch.cuda.synchronize()
    ms = (time.perf_counter() - t0) / 20 * 1000
    Image.fromarray(
        (out[0].cpu().permute(1, 2, 0).numpy() * 255).clip(0, 255).astype("uint8")
    ).save(OUT / f"backend_{name}_{model}.png")
    print(f"{name:10} {model:16} {ms:6.1f} ms/frame  -> {1000/ms:5.1f} fps  models={entry['models']}")
