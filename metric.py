import pathlib
import sys

import numpy as np
from PIL import Image

SRC = pathlib.Path(sys.argv[1])
OUT = pathlib.Path(sys.argv[2])


def load(folder):
    return [np.asarray(Image.open(f).convert("RGB"), dtype=np.float32) for f in sorted(folder.glob("f_*.png"))]


def energy(frames):
    d = [np.abs(b - a).mean() for a, b in zip(frames, frames[1:])]
    return float(np.mean(d)), float(np.max(d))


def jitter(frames):
    m = np.array([f.reshape(-1, 3).mean(axis=0) for f in frames])
    return float(np.abs(np.diff(m, axis=0)).mean())


src = load(SRC)
out = load(OUT)
h, w = out[0].shape[:2]
src_r = [np.asarray(Image.fromarray(f.astype(np.uint8)).resize((w, h), Image.LANCZOS), dtype=np.float32) for f in src]

sm, sx = energy(src_r)
om, ox = energy(out)
print(f"frames {len(out)}  {w}x{h}")
print(f"source  temporal mean {sm:.2f}  max {sx:.2f}  colour step {jitter(src_r):.2f}")
print(f"styled  temporal mean {om:.2f}  max {ox:.2f}  colour step {jitter(out):.2f}")
print(f"flicker x{om/sm:.2f}   colour drift x{jitter(out)/jitter(src_r):.2f}")
