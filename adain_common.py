"""Shared pieces: VGG-19 encoder, AdaIN decoder, weight downloads.

VGG-19 is truncated at relu4_1 (the layer the original paper conditions on) and the
decoder mirrors it. Both files are fetched on first use and cached next to this module.
"""

from __future__ import annotations

import pathlib
import subprocess

import torch
import torch.nn as nn

ROOT = pathlib.Path(__file__).resolve().parent
VGG_PATH = ROOT / "vgg_normalised.pth"
DECODER_PATH = ROOT / "decoder.pth"

_nvenc: bool | None = None


def nvenc_available() -> bool:
    """Whether this ffmpeg build can encode h264 with NVENC."""
    global _nvenc
    if _nvenc is None:
        try:
            out = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"],
                                 capture_output=True, text=True, timeout=20)
            _nvenc = "h264_nvenc" in (out.stdout or "")
        except Exception:
            _nvenc = False
    return _nvenc


def pick_encoder(requested: str = "auto") -> str:
    """auto -> NVENC when available, x264 otherwise; an explicit choice is kept."""
    if requested in ("nvenc", "libx264"):
        return requested
    return "nvenc" if nvenc_available() else "libx264"

# Public mirrors of the weights the reference implementation ships with.
VGG_URL = "https://huggingface.co/Curise/FreestyleRet/resolve/main/vgg_normalised.pth"
DECODER_URL = "https://raw.githubusercontent.com/Impasto-Lab/AdaIN/main/models/decoder.pth"

# VGG-19 up to relu4_1: conv output channels, "M" = 2x2 max pooling.
VGG_CONFIG = [64, 64, "M", 128, 128, "M", 256, 256, 256, 256, "M", 512]
DECODER_CHANNELS = [256, 256, 256, 256, 128, 128, 64, 64, 3]
UPSAMPLE_AFTER = {0, 4, 6}


def _download(url: str, path: pathlib.Path) -> None:
    if path.is_file():
        return
    print(f"downloading {path.name} ...", flush=True)
    torch.hub.download_url_to_file(url, str(path), progress=True)


def ensure_weights() -> None:
    _download(VGG_URL, VGG_PATH)
    _download(DECODER_URL, DECODER_PATH)


def build_vgg_features() -> nn.Sequential:
    layers = [nn.Conv2d(3, 3, 1)]
    in_ch = 3
    for value in VGG_CONFIG:
        if value == "M":
            layers.append(nn.MaxPool2d(2, 2, ceil_mode=True))
        else:
            layers += [nn.ReflectionPad2d(1), nn.Conv2d(in_ch, value, 3), nn.ReLU()]
            in_ch = value
    return nn.Sequential(*layers)


def build_decoder() -> nn.Sequential:
    layers = []
    in_ch = 512
    for index, out_ch in enumerate(DECODER_CHANNELS):
        layers += [nn.ReflectionPad2d(1), nn.Conv2d(in_ch, out_ch, 3)]
        if index < len(DECODER_CHANNELS) - 1:
            layers.append(nn.ReLU())
        if index in UPSAMPLE_AFTER:
            layers.append(nn.Upsample(scale_factor=2, mode="nearest"))
        in_ch = out_ch
    return nn.Sequential(*layers)


def load_vgg(device: torch.device, half: bool = False) -> nn.Sequential:
    ensure_weights()
    vgg = build_vgg_features()
    state = torch.load(VGG_PATH, map_location="cpu", weights_only=True)
    depth = len(vgg)
    vgg.load_state_dict({k: v for k, v in state.items() if int(k.split(".")[0]) < depth})
    vgg = vgg.to(device).eval().requires_grad_(False)
    return vgg.half() if half else vgg


def load_decoder(device: torch.device, half: bool = False) -> nn.Sequential:
    ensure_weights()
    decoder = build_decoder()
    decoder.load_state_dict(torch.load(DECODER_PATH, map_location="cpu", weights_only=True))
    decoder = decoder.to(device).eval().requires_grad_(False)
    return decoder.half() if half else decoder


def calc_mean_std(x: torch.Tensor, eps: float = 1e-5):
    """Channel-wise (mean, std) of NCHW features, each shaped (N, C, 1, 1)."""
    var, mean = torch.var_mean(x, dim=(2, 3), correction=0, keepdim=True)
    return mean, (var + eps).sqrt()


def adain(content: torch.Tensor, s_mean: torch.Tensor, s_std: torch.Tensor) -> torch.Tensor:
    c_mean, c_std = calc_mean_std(content)
    return (content - c_mean) / c_std * s_std + s_mean
