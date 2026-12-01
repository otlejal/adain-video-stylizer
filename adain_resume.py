"""Resumable AdaIN run: frames on disk, so an interrupted job continues where it stopped.

Slower than adain_v4.py because every frame is written and read as PNG, but the progress
survives a crash. Use it for long videos.
"""

from __future__ import annotations

import argparse
import pathlib
import subprocess
import time

import numpy as np
import torch
from PIL import Image
from torchvision import transforms

from adain_common import ROOT, adain, calc_mean_std, load_decoder, load_vgg

CACHE = ROOT / "cache"


def probe(source: pathlib.Path, entries: str) -> list[str]:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", entries, "-of", "csv=p=0", str(source)],
        capture_output=True, text=True,
    )
    return [p for p in out.stdout.strip().split(",") if p]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--source", required=True)
    ap.add_argument("--style", default="brightkaleido")
    ap.add_argument("--alpha", type=float, default=0.9)
    ap.add_argument("--batch", type=int, default=16)
    ap.add_argument("--crf", type=int, default=20)
    ap.add_argument("--out", default=None, help="default: <source name>_<style>.mp4")
    args = ap.parse_args()

    source = pathlib.Path(args.source).resolve()
    style_path = ROOT / "styles" / f"{args.style}.png"
    if not style_path.is_file():
        raise SystemExit(f"style not found: {style_path}")

    in_dir = CACHE / "in"
    out_dir = CACHE / f"out_{args.style}"
    in_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    marker = CACHE / "source.txt"
    same = marker.is_file() and marker.read_text(encoding="utf-8") == str(source)
    if not same:
        print("new source, clearing cache", flush=True)
        for folder in (in_dir, out_dir):
            for old in folder.glob("f_*.png"):
                old.unlink()
        subprocess.run([
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-i", str(source), "-start_number", "0", str(in_dir / "f_%05d.png"),
        ], check=True)
        marker.write_text(str(source), encoding="utf-8")

    files = sorted(in_dir.glob("f_*.png"))
    fps = probe(source, "stream=r_frame_rate") or ["25/1"]
    print(f"{len(files)} frames, {fps[0]} fps", flush=True)

    device = torch.device("cuda") if torch.cuda.is_available() else torch.device("cpu")
    torch.backends.cudnn.benchmark = True
    vgg = load_vgg(device)
    decoder = load_decoder(device)

    to_tensor = transforms.ToTensor()
    style = to_tensor(Image.open(style_path).convert("RGB")).unsqueeze(0).to(device)
    with torch.inference_mode():
        s_mean, s_std = calc_mean_std(vgg(style))

    t0 = time.time()
    done = 0
    for start in range(0, len(files), args.batch):
        chunk = [p for p in files[start : start + args.batch] if not (out_dir / p.name).exists()]
        if not chunk:
            continue
        batch = torch.stack([to_tensor(Image.open(p).convert("RGB")) for p in chunk]).to(device)
        with torch.inference_mode():
            content_f = vgg(batch)
            target = adain(content_f, s_mean, s_std)
            target = args.alpha * target + (1 - args.alpha) * content_f
            out = decoder(target).clamp(0, 1)
        for src_file, tensor in zip(chunk, out):
            arr = (tensor.cpu().permute(1, 2, 0).numpy() * 255).round().clip(0, 255).astype("uint8")
            Image.fromarray(arr).save(out_dir / src_file.name)
        done += len(chunk)
        elapsed = time.time() - t0
        print(f"{done}/{len(files)}  {done / elapsed:.1f} fps  {elapsed:.0f}s", flush=True)

    final = pathlib.Path(args.out) if args.out else source.with_name(f"{source.stem}_{args.style}.mp4")
    print("encoding with original audio...", flush=True)
    subprocess.run([
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-framerate", fps[0], "-i", str(out_dir / "f_%05d.png"),
        "-i", str(source),
        "-map", "0:v:0", "-map", "1:a:0",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", str(args.crf), "-preset", "medium",
        "-c:a", "copy", "-shortest", str(final),
    ], check=True)
    print(f"saved {final} ({final.stat().st_size // 1024 // 1024} MB)")


if __name__ == "__main__":
    main()
