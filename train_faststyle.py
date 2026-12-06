"""Train a fast-style network on your own content frames and one style picture.

Johnson-style training: a single feed-forward net learns to reproduce the style, so inference is
one small forward pass (~8 ms) instead of VGG + AdaIN (~13 ms).

    python train_faststyle.py --style styles/liquid.png --content app/uploads --steps 2000
    python train_faststyle.py --style styles/liquid.png --video work/den.mp4 --steps 2000

Content can be a folder of images or a video (frames are sampled from it). Output goes to
`faststyles/<name>.pth` and shows up as a backend model on the next page load.
"""

from __future__ import annotations

import argparse
import pathlib
import random
import subprocess
import time

import numpy as np
import torch
import torch.nn as nn
from PIL import Image

from adain_common import VGG_PATH, build_vgg_features
from backends import FASTSTYLES, STYLES, _TransformerNet

ROOT = pathlib.Path(__file__).resolve().parent
LAYERS = {3: "relu1_1", 10: "relu2_1", 17: "relu3_1", 30: "relu4_1"}


def build_vgg(device: torch.device) -> nn.Sequential:
    vgg = build_vgg_features()
    state = torch.load(VGG_PATH, map_location="cpu", weights_only=True)
    vgg.load_state_dict({k: v for k, v in state.items() if int(k.split(".")[0]) < len(vgg)})
    return vgg.to(device).eval().requires_grad_(False)


def features(vgg: nn.Sequential, x: torch.Tensor) -> dict[str, torch.Tensor]:
    out, y = {}, x
    for index, layer in enumerate(vgg):
        y = layer(y)
        if index in LAYERS:
            out[LAYERS[index]] = y
    return out


def gram(f: torch.Tensor) -> torch.Tensor:
    b, c, h, w = f.shape
    flat = f.view(b, c, h * w)
    return flat @ flat.transpose(1, 2) / (c * h * w)


def video_frames(video: pathlib.Path, count: int, cache: pathlib.Path) -> list[pathlib.Path]:
    cache.mkdir(parents=True, exist_ok=True)
    existing = sorted(cache.glob("c_*.jpg"))
    if len(existing) >= count:
        return existing[:count]
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(video)],
        capture_output=True, text=True,
    )
    duration = float(probe.stdout.strip() or 10)
    step = max(0.5, duration / (count + 1))
    for i in range(count):
        t = step * (i + 1)
        subprocess.run([
            "ffmpeg", "-v", "error", "-y", "-ss", f"{t:.2f}", "-i", str(video),
            "-frames:v", "1", "-q:v", "3", str(cache / f"c_{i:04d}.jpg"),
        ], check=False)
    return sorted(cache.glob("c_*.jpg"))


def load_crop(path: pathlib.Path, size: int) -> torch.Tensor:
    img = Image.open(path).convert("RGB")
    w, h = img.size
    side = min(w, h)
    left = random.randint(0, w - side)
    top = random.randint(0, h - side)
    img = img.crop((left, top, left + side, top + side)).resize((size, size), Image.BILINEAR)
    if random.random() < 0.5:
        img = img.transpose(Image.FLIP_LEFT_RIGHT)
    arr = np.asarray(img, dtype=np.float32) / 255.0
    return torch.from_numpy(arr).permute(2, 0, 1)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--style", required=True, help="style image path")
    ap.add_argument("--content", default=None,
                    help="folder with content images (default: assets/content)")
    ap.add_argument("--video", default=None, help="video to sample content frames from")
    ap.add_argument("--name", default=None, help="model name, default = style stem")
    ap.add_argument("--steps", type=int, default=2000)
    ap.add_argument("--batch", type=int, default=4)
    ap.add_argument("--size", type=int, default=256)
    ap.add_argument("--style-weight", type=float, default=2e3)
    ap.add_argument("--content-weight", type=float, default=1.0)
    ap.add_argument("--lr", type=float, default=1e-3)
    ap.add_argument("--clip", type=float, default=5.0, help="gradient norm clip")
    ap.add_argument("--frames", type=int, default=200, help="frames to sample from a video")
    ap.add_argument("--device", default="auto", choices=["auto", "cuda", "cpu"])
    args = ap.parse_args()

    import backends

    backends.set_device_mode(args.device)
    device = backends.resolve_device(args.device)
    if device.type == "cpu":
        print("training on CPU: this will take hours, not minutes", flush=True)
    style_path = pathlib.Path(args.style)
    if not style_path.is_file():
        raise SystemExit(f"style not found: {style_path}")
    name = args.name or style_path.stem

    if args.video:
        paths = video_frames(pathlib.Path(args.video), args.frames, ROOT / "cache" / "content")
    else:
        folder = pathlib.Path(args.content) if args.content else ROOT / "assets" / "content"
        if not folder.is_dir():
            raise SystemExit(f"content folder not found: {folder}")
        paths = sorted(p for p in folder.rglob("*")
                       if p.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"})
    if not paths:
        raise SystemExit("no content images found")

    print(f"{len(paths)} content images, style {style_path.name}, {args.steps} steps on {device}", flush=True)

    vgg = build_vgg(device)
    net = _TransformerNet(track_stats=False).to(device).train()

    style = load_crop(style_path, args.size).unsqueeze(0).to(device)
    with torch.no_grad():
        style_feats = features(vgg, style)
        style_grams = {k: gram(v) for k, v in style_feats.items()}

    optimizer = torch.optim.Adam(net.parameters(), lr=args.lr)
    t0 = time.time()
    running = 0.0

    for step in range(1, args.steps + 1):
        batch = torch.stack([load_crop(random.choice(paths), args.size) for _ in range(args.batch)]).to(device)
        out = net(batch * 255.0) / 255.0

        out_feats = features(vgg, out)
        with torch.no_grad():
            content_feats = features(vgg, batch)

        content_loss = sum(
            nn.functional.mse_loss(out_feats[k], content_feats[k]) for k in ("relu3_1",)
        )
        style_loss = sum(
            nn.functional.mse_loss(gram(out_feats[k]), style_grams[k]) for k in LAYERS.values()
        )
        loss = args.content_weight * content_loss + args.style_weight * style_loss

        optimizer.zero_grad(set_to_none=True)
        loss.backward()
        torch.nn.utils.clip_grad_norm_(net.parameters(), args.clip)
        optimizer.step()

        running += float(loss)
        if step % 50 == 0 or step == args.steps:
            elapsed = time.time() - t0
            print(f"step {step}/{args.steps}  loss {running/50:.1f}  "
                  f"{elapsed:.0f}s  {step/elapsed:.1f} it/s", flush=True)
            running = 0.0

    FASTSTYLES.mkdir(exist_ok=True)
    out_path = FASTSTYLES / f"{name}.pth"
    torch.save({k: v for k, v in net.state_dict().items()}, out_path)
    size_mb = out_path.stat().st_size / 1024 / 1024
    print(f"saved {out_path} ({size_mb:.1f} MB) in {time.time()-t0:.0f}s", flush=True)


if __name__ == "__main__":
    main()
