"""Style backends: one interface, several models.

Every backend takes a batch of frames (N, 3, H, W) in [0, 1] and returns stylized frames of the
same shape. The app and the file pipeline only talk to this interface, so a new model means a new
class here and nothing else.

    adain     — VGG19 + AdaIN. Any reference image, ~14 ms/frame at 640x480.
    faststyle — Johnson feed-forward nets. One net per style, ~4 ms/frame at 640x480.
"""

from __future__ import annotations

import os
import pathlib
from dataclasses import dataclass

import torch
import torch.nn as nn
from PIL import Image

ROOT = pathlib.Path(__file__).resolve().parent
STYLES = ROOT / "styles"
FASTSTYLES = ROOT / "faststyles"


@dataclass(frozen=True)
class StyleModel:
    backend: str
    name: str
    label: str

    @property
    def id(self) -> str:
        return f"{self.backend}:{self.name}"


class Backend:
    id = ""
    label = ""

    def __init__(self, device: torch.device, half: bool = True) -> None:
        self.device = device
        self.half = half

    def models(self) -> list[StyleModel]:
        raise NotImplementedError

    def stylize(self, x: torch.Tensor, model: str, alpha: float) -> torch.Tensor:
        """x: (N, 3, H, W) float32 in [0, 1] -> same shape."""
        raise NotImplementedError

    def warmup(self, height: int, width: int) -> None:
        with torch.inference_mode():
            self.stylize(torch.zeros(1, 3, height, width, device=self.device), self.models()[0].name, 1.0)


# ── AdaIN ─────────────────────────────────────────────────────────────────────

class AdainBackend(Backend):
    id = "adain"
    label = "AdaIN (любая картинка)"

    def __init__(self, device: torch.device, half: bool = True) -> None:
        super().__init__(device, half)
        from adain_common import load_decoder, load_vgg

        self.vgg = load_vgg(device, half)
        self.decoder = load_decoder(device, half)
        self._stats: dict = {}

    def models(self) -> list[StyleModel]:
        return [StyleModel(self.id, p.stem, p.stem) for p in sorted(STYLES.glob("*.png"))]

    def _style_stats(self, name: str):
        path = STYLES / f"{name}.png"
        if not path.is_file():
            raise KeyError(f"style {name} not found")
        key = (name, path.stat().st_mtime)
        if key not in self._stats:
            arr = torch.from_numpy(
                __import__("numpy").asarray(Image.open(path).convert("RGB"))
            ).permute(2, 0, 1).unsqueeze(0).float().div_(255.0).to(self.device)
            if self.half:
                arr = arr.half()
            from adain_common import calc_mean_std

            with torch.inference_mode():
                self._stats[key] = calc_mean_std(self.vgg(arr))
        return self._stats[key]

    def stylize(self, x: torch.Tensor, model: str, alpha: float) -> torch.Tensor:
        from adain_common import adain, calc_mean_std

        s_mean, s_std = self._style_stats(model)
        t = x.to(self.device)
        t = t.half() if self.half else t
        with torch.inference_mode():
            content_f = self.vgg(t)
            c_mean, c_std = calc_mean_std(content_f)
            target = (content_f - c_mean) / c_std * s_std + s_mean
            target = alpha * target + (1 - alpha) * content_f
            out = self.decoder(target)
        return out.float().clamp(0, 1)


# ── Johnson feed-forward ──────────────────────────────────────────────────────

class _ConvLayer(nn.Module):
    def __init__(self, in_ch: int, out_ch: int, kernel: int, stride: int) -> None:
        super().__init__()
        self.reflection_pad = nn.ReflectionPad2d(kernel // 2)
        self.conv2d = nn.Conv2d(in_ch, out_ch, kernel, stride)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.conv2d(self.reflection_pad(x))


class _ResidualBlock(nn.Module):
    def __init__(self, channels: int, track_stats: bool = False) -> None:
        super().__init__()
        self.conv1 = _ConvLayer(channels, channels, 3, 1)
        self.in1 = nn.InstanceNorm2d(channels, affine=True, track_running_stats=track_stats)
        self.conv2 = _ConvLayer(channels, channels, 3, 1)
        self.in2 = nn.InstanceNorm2d(channels, affine=True, track_running_stats=track_stats)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return x + self.in2(self.conv2(torch.relu(self.in1(self.conv1(x)))))


class _UpsampleConvLayer(nn.Module):
    def __init__(self, in_ch: int, out_ch: int, kernel: int, stride: int, upsample: int | None) -> None:
        super().__init__()
        self.reflection_pad = nn.ReflectionPad2d(kernel // 2)
        self.conv2d = nn.Conv2d(in_ch, out_ch, kernel, stride)
        self.upsample = nn.Upsample(scale_factor=upsample, mode="nearest") if upsample else None

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        if self.upsample is not None:
            x = self.upsample(x)
        return self.conv2d(self.reflection_pad(x))


class _TransformerNet(nn.Module):
    """The pytorch/examples fast_neural_style network (Johnson et al.).

    The shipped checkpoints carry useless running statistics, so InstanceNorm must use
    batch statistics; input is expected in 0..255 like in the original repo.
    """

    def __init__(self, track_stats: bool = False) -> None:
        super().__init__()

        def norm(ch: int) -> nn.InstanceNorm2d:
            return nn.InstanceNorm2d(ch, affine=True, track_running_stats=track_stats)

        self.conv1 = _ConvLayer(3, 32, 9, 1)
        self.in1 = norm(32)
        self.conv2 = _ConvLayer(32, 64, 3, 2)
        self.in2 = norm(64)
        self.conv3 = _ConvLayer(64, 128, 3, 2)
        self.in3 = norm(128)
        self.res1 = _ResidualBlock(128, track_stats)
        self.res2 = _ResidualBlock(128, track_stats)
        self.res3 = _ResidualBlock(128, track_stats)
        self.res4 = _ResidualBlock(128, track_stats)
        self.res5 = _ResidualBlock(128, track_stats)
        self.deconv1 = _UpsampleConvLayer(128, 64, 3, 1, 2)
        self.in4 = norm(64)
        self.deconv2 = _UpsampleConvLayer(64, 32, 3, 1, 2)
        self.in5 = norm(32)
        self.deconv3 = _ConvLayer(32, 3, 9, 1)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        y = torch.relu(self.in1(self.conv1(x)))
        y = torch.relu(self.in2(self.conv2(y)))
        y = torch.relu(self.in3(self.conv3(y)))
        y = self.res1(y)
        y = self.res2(y)
        y = self.res3(y)
        y = self.res4(y)
        y = self.res5(y)
        y = torch.relu(self.in4(self.deconv1(y)))
        y = torch.relu(self.in5(self.deconv2(y)))
        return self.deconv3(y)


class FastStyleBackend(Backend):
    id = "faststyle"
    label = "Fast style (7 МБ, быстрый)"

    def __init__(self, device: torch.device, half: bool = True) -> None:
        super().__init__(device, half)
        self._nets: dict = {}

    def models(self) -> list[StyleModel]:
        return [StyleModel(self.id, p.stem, p.stem) for p in sorted(FASTSTYLES.glob("*.pth"))]

    def _net(self, name: str) -> nn.Module:
        if name not in self._nets:
            path = FASTSTYLES / f"{name}.pth"
            if not path.is_file():
                raise KeyError(f"model {name} not found")
            state = torch.load(path, map_location="cpu", weights_only=True)
            # drop the unusable running statistics, the net normalises per instance
            state = {k: v for k, v in state.items()
                     if not k.endswith(("running_mean", "running_var", "num_batches_tracked"))}
            net = _TransformerNet(track_stats=False)
            net.load_state_dict(state)
            net = net.to(self.device).eval().requires_grad_(False)
            if self.half:
                net = net.half()
            self._nets[name] = net
        return self._nets[name]

    def stylize(self, x: torch.Tensor, model: str, alpha: float) -> torch.Tensor:
        net = self._net(model)
        x = x.to(self.device)
        t = (x * 255.0).half() if self.half else x * 255.0
        with torch.inference_mode():
            out = (net(t) / 255.0).float().clamp(0, 1)
        return alpha * out + (1 - alpha) * x


# ── WCT2 (wavelet whitening-colouring) ───────────────────────────────────────

class Wct2Backend(Backend):
    """Whitening-colouring transform on wavelet features (clovaai/WCT2).

    Keeps structure better than AdaIN because the transfer happens per wavelet band, but the SVD
    per level makes it much slower — fine for files, too slow for a live camera.
    """

    id = "wct2"
    label = "WCT2 (детали, медленный)"

    def __init__(self, device: torch.device, half: bool = True) -> None:
        # SVD is stable only in fp32, so this backend never runs in half precision
        super().__init__(device, half=False)
        from wct2.core import feature_wct
        from wct2.model import WaveDecoder, WaveEncoder

        self._feature_wct = feature_wct
        self.encoder = WaveEncoder("sum").to(device).eval()
        self.decoder = WaveDecoder("sum").to(device).eval()
        self.encoder.load_state_dict(
            torch.load(ROOT / "wct2" / "wave_encoder_sum_l4.pth", map_location="cpu", weights_only=True)
        )
        self.decoder.load_state_dict(
            torch.load(ROOT / "wct2" / "wave_decoder_sum_l4.pth", map_location="cpu", weights_only=True)
        )
        self.encoder.requires_grad_(False)
        self.decoder.requires_grad_(False)
        self._style_cache: dict = {}

    def models(self) -> list[StyleModel]:
        return [StyleModel(self.id, p.stem, p.stem) for p in sorted(STYLES.glob("*.png"))]

    def _all_features(self, x: torch.Tensor):
        skips: dict = {}
        feats: dict = {"encoder": {}, "decoder": {}}
        with torch.inference_mode():
            for level in (1, 2, 3, 4):
                x = self.encoder.encode(x, skips, level)
                feats["encoder"][level] = x
            for level in (4, 3, 2):
                x = self.decoder.decode(x, skips, level)
                feats["decoder"][level - 1] = x
        return feats, skips

    def _style(self, name: str):
        path = STYLES / f"{name}.png"
        if not path.is_file():
            raise KeyError(f"style {name} not found")
        key = (name, path.stat().st_mtime)
        if key not in self._style_cache:
            arr = torch.from_numpy(
                __import__("numpy").asarray(Image.open(path).convert("RGB"))
            ).permute(2, 0, 1).unsqueeze(0).float().div_(255.0).to(self.device)
            self._style_cache[key] = self._all_features(arr)
        return self._style_cache[key]

    def stylize(self, x: torch.Tensor, model: str, alpha: float) -> torch.Tensor:
        style_feats, style_skips = self._style(model)
        device = self.device
        skips: dict = {}
        y = x.to(device).float()
        with torch.inference_mode():
            for level in (1, 2, 3, 4):
                y = self.encoder.encode(y, skips, level)
                y = self._feature_wct(y, style_feats["encoder"][level], alpha=alpha, device=device)
            for skip_level in ("pool1", "pool2", "pool3"):
                for component in (0, 1, 2):
                    skips[skip_level][component] = self._feature_wct(
                        skips[skip_level][component],
                        style_skips[skip_level][component],
                        alpha=alpha,
                        device=device,
                    )
            for level in (4, 3, 2, 1):
                if level in style_feats["decoder"]:
                    y = self._feature_wct(y, style_feats["decoder"][level], alpha=alpha, device=device)
                y = self.decoder.decode(y, skips, level)
        return y.clamp(0, 1)


# ── registry ──────────────────────────────────────────────────────────────────

BACKENDS: dict[str, type[Backend]] = {
    AdainBackend.id: AdainBackend,
    FastStyleBackend.id: FastStyleBackend,
    Wct2Backend.id: Wct2Backend,
}

_instances: dict[str, Backend] = {}
_device_mode = "auto"
_threads_ready = False


def _cpu_threads() -> int:
    """Up to 8 threads: measured on 6c/12t, 8 and 12 give the same speed while 6 is slower."""
    override = os.environ.get("ADAIN_THREADS", "").strip()
    if override.isdigit() and int(override) > 0:
        return int(override)
    return max(2, min(8, os.cpu_count() or 4))


def _configure_threads(device: torch.device) -> None:
    """One thread on GPU (the work is there, extra threads only spin), physical cores on CPU."""
    threads = _cpu_threads() if device.type == "cpu" else 1
    torch.set_num_threads(threads)
    if not _threads_ready:
        try:
            torch.set_num_interop_threads(1)
        except RuntimeError:
            pass
        globals()["_threads_ready"] = True


def resolve_device(mode: str = "auto") -> torch.device:
    """auto -> CUDA when present, CPU otherwise; explicit modes are honoured or refused."""
    cuda = torch.cuda.is_available()
    if mode == "cpu":
        return torch.device("cpu")
    if mode == "cuda":
        if not cuda:
            raise RuntimeError("CUDA недоступна: установите GPU-сборку torch или выберите CPU")
        return torch.device("cuda")
    return torch.device("cuda") if cuda else torch.device("cpu")


def device_info() -> dict:
    cuda = torch.cuda.is_available()
    name = ""
    if cuda:
        try:
            name = torch.cuda.get_device_name(0)
        except Exception:
            name = "CUDA"
    return {
        "mode": _device_mode,
        "resolved": resolve_device(_device_mode).type,
        "cuda_available": cuda,
        "device_name": name or torch.cuda.device_count() and "CUDA" or "CPU",
    }


def set_device_mode(mode: str) -> dict:
    """Switch between auto / cuda / cpu and drop cached models built for the old device."""
    global _device_mode
    if mode not in ("auto", "cuda", "cpu"):
        raise ValueError(f"unknown device mode {mode}")
    if mode == "cuda" and not torch.cuda.is_available():
        raise RuntimeError("CUDA недоступна на этой машине")
    _device_mode = mode
    _instances.clear()
    _configure_threads(resolve_device(mode))
    if torch.cuda.is_available():
        torch.cuda.empty_cache()
    return device_info()


def get_backend(name: str, device: torch.device | None = None, half: bool | None = None) -> Backend:
    if device is None:
        device = resolve_device(_device_mode)
    _configure_threads(device)
    if half is None:
        half = device.type == "cuda"
    if name not in _instances:
        if name not in BACKENDS:
            raise KeyError(f"unknown backend {name}")
        _instances[name] = BACKENDS[name](device, half)
    return _instances[name]


def catalogue() -> list[dict]:
    """What the UI shows: every backend with its models, without loading weights."""
    out = []
    for name, cls in BACKENDS.items():
        if name == FastStyleBackend.id:
            models = [p.stem for p in sorted(FASTSTYLES.glob("*.pth"))]
        else:
            models = [p.stem for p in sorted(STYLES.glob("*.png"))]
        out.append({"id": name, "label": cls.label, "models": models})
    return out
