"""Run the same frames through every style in styles/, to compare looks side by side."""

from __future__ import annotations

import argparse
import pathlib
import time

import numpy as np
import torch
from PIL import Image

from adain_common import ROOT, adain, calc_mean_std, load_decoder, load_vgg


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--frames", required=True, help="folder with f_*.png frames")
    ap.add_argument("--alpha", type=float, default=0.9)
    ap.add_argument("--batch", type=int, default=12)
    ap.add_argument("--suffix", default="", help="appended to every output folder name")
    args = ap.parse_args()

    frames_dir = pathlib.Path(args.frames)
    files = sorted(frames_dir.glob("f_*.png"))
    if not files:
        raise SystemExit(f"no f_*.png frames in {frames_dir}")

    device = torch.device("cuda") if torch.cuda.is_available() else torch.device("cpu")
    half = device.type == "cuda"
    torch.backends.cudnn.benchmark = True
    vgg = load_vgg(device, half)
    decoder = load_decoder(device, half)

    def load(path: pathlib.Path) -> torch.Tensor:
        arr = np.asarray(Image.open(path).convert("RGB"), dtype=np.float32) / 255.0
        t = torch.from_numpy(arr).permute(2, 0, 1).unsqueeze(0)
        return t.half().to(device) if half else t.to(device)

    for style_path in sorted((ROOT / "styles").glob("*.png")):
        name = style_path.stem
        out_dir = ROOT / f"out_{name}{args.suffix}"
        out_dir.mkdir(parents=True, exist_ok=True)

        style = load(style_path)
        with torch.inference_mode():
            s_mean, s_std = calc_mean_std(vgg(style))

        t0 = time.time()
        for start in range(0, len(files), args.batch):
            chunk = files[start : start + args.batch]
            batch = torch.cat([load(p) for p in chunk], dim=0)
            with torch.inference_mode():
                content_f = vgg(batch)
                target = adain(content_f, s_mean, s_std)
                target = args.alpha * target + (1 - args.alpha) * content_f
                out = decoder(target).float().clamp(0, 1)
            for src_file, tensor in zip(chunk, out):
                arr = (tensor.cpu().permute(1, 2, 0).numpy() * 255).round().clip(0, 255).astype("uint8")
                Image.fromarray(arr).save(out_dir / src_file.name)
        elapsed = time.time() - t0
        print(f"{name}: {len(files)} frames in {elapsed:.1f}s = {len(files) / elapsed:.1f} fps", flush=True)


if __name__ == "__main__":
    main()
