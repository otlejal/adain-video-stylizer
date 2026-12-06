# adain-video-stylizer

Per-frame neural style transfer for video: every frame goes through VGG-19 → AdaIN → decoder,
then the frames are muxed back into an MP4 with the original audio.

The look is defined by a **single reference image**, so the same style statistics are applied to
every frame. That means no per-frame flicker and no colour drift — unlike diffusion-based
video-to-video, which has to fight temporal consistency.

On an RTX 3080 Ti it runs at **15–16 fps at 1080×1440**, so a 4-minute clip renders in ~8 minutes.

*Покадровая стилизация видео через AdaIN. Стиль задаётся одной картинкой-референсом,
мерцания нет. 4-минутный ролик в 1080×1440 рендерится примерно за 8 минут.*

---

## Features

- **No flicker.** Style statistics are computed once and reused, so the palette is stable.
- **Fast.** Raw ffmpeg pipes, fp16, overlapped reads/writes, NVENC — no intermediate files.
- **Any style.** Drop any image into `styles/` and use it as a reference.
- **Resumable mode** for long videos (`adain_resume.py`).
- **OOM guard.** If VRAM runs out, the batch is halved and the pass retried instead of crashing.

---

## Requirements

- NVIDIA GPU (tested on RTX 3080 Ti 20 GB; 8 GB works with a smaller batch)
- `ffmpeg` and `ffprobe` in `PATH`, preferably with `h264_nvenc`
- Python 3.10+ with `torch`, `torchvision`, `Pillow`, `numpy`

```bash
pip install torch torchvision pillow numpy
```

Verify CUDA is visible:

```bash
python -c "import torch; print(torch.__version__, torch.cuda.is_available())"
```

On first run the script downloads `vgg_normalised.pth` (~76 MB) and `decoder.pth` (~14 MB) next
to `adain_common.py`. Both are git-ignored.

---

## Usage

```bash
python adain_v4.py \
  --source input.mp4 \
  --out output.mp4 \
  --style brightkaleido \
  --alpha 0.9 \
  --batch 12 \
  --crf 20
```

Audio is taken from `--source` and the duration is trimmed with `-shortest`.

### Parameters

| Flag | Default | Meaning |
|---|---|---|
| `--source` | required | input video (anything ffmpeg reads) |
| `--out` | required | output mp4 |
| `--style` | `brightkaleido` | file name in `styles/` without extension |
| `--alpha` | `0.9` | style strength: 0 = source, 1 = style only |
| `--width` / `--height` | 1080×1440 | working size; no rescale when it matches the source |
| `--batch` | `12` | frames per GPU pass — the main memory knob |
| `--read-frames` | `16` | frames per pipe read; 1 is much slower |
| `--crf` | `20` | output quality (`-cq` for NVENC) |
| `--fps` | source | override output frame rate |
| `--max-frames` | 0 (all) | render only the first N frames, handy for previews |
| `--encoder` | `nvenc` | `nvenc` or `libx264` |

### Memory

Peak VRAM grows roughly linearly with the batch:

| Resolution | Batch | VRAM |
|---|---|---|
| 1080×1440 | 12 | ~15 GB |
| 1080×1440 | 8 | ~11 GB |
| 540×720 | 24 | ~8 GB |

---

## Web UI

A local control panel: pick a video, pick a style, tweak the output and watch the progress.

**Windows:** double-click `run.bat` (or run it from a terminal). It finds a Python that already
has the dependencies — the `py` launcher, `python` on `PATH`, or a local Unsloth Studio venv —
and offers to install anything missing.

**Any OS:**

```bash
pip install -r app/requirements.txt
python app/launcher.py
```

It starts the server on `http://127.0.0.1:7860` and opens a chromeless window using Edge or
Chrome in `--app` mode, so there is no address bar and no extra dependency (WebView2 ships with
Windows). If neither browser is found it falls back to the default one.

Prefer the terminal? Run the server alone:

```bash
cd app
python -m uvicorn server:app --port 7860
```

What it does:

- **video** — drag & drop, shows resolution, duration, frame count, fps and whether audio is present;
- **styles** — gallery with previews, click to pick, `+ Добавить` uploads a new reference into `styles/`;
- **output** — size as a scale of the source (`1×`, `75 %`, `50 %`) or explicit dimensions, style
  strength, CRF, batch, encoder;
- **preview** — renders the first 2/5/15 seconds before committing to the whole clip;
- **progress** — frame counter, live fps, ETA and the pipeline log.

The UI is a thin wrapper: a render is a subprocess of `adain_v4.py`, one job at a time, output in
`app/outputs/`, uploads in `app/uploads/`. Both folders are git-ignored.

Smoke test without a browser:

```bash
python app/test_app.py
```

The window uses `app/icon.ico` (also served as the favicon), and the server shuts down when the
window is closed — or immediately via the **Выход** button.

---

## Live camera

`Камера` in the top bar (or `/realtime.html`) turns the webcam into a live stylized feed.

Capture goes through ffmpeg DirectShow, every frame is processed on the GPU and encoded to JPEG
once; that single JPEG is fanned out to every subscriber.

- **29 fps** at 640×480, **28 fps** at 480×360 on the RTX 3080 Ti.
- Settings apply live: style, strength and JPEG quality take effect on the next frame, while a
  resolution change restarts the capture on its own.

Where a live frame goes at 640×480 (RTX 3080 Ti):

| Stage | Cost |
|---|---|
| wait for the next camera frame | 16 ms (idle) |
| tensor prep | 1 ms |
| VGG + AdaIN + decoder on GPU | 14 ms |
| transfer + JPEG (own thread) | 2.5 ms |

So 640×480 holds a full 30 fps. Higher sizes are GPU-bound, and the `half` mode runs the
network at half size and upscales the result on the card, which keeps the stream resolution:

| Output | Mode | fps |
|---|---|---|
| 640×480 | full | 30 |
| 960×720 | full | 25 |
| 1280×720 | full | 22 |
| **1280×720** | **half** | **30** |
| 1920×1080 | full | 9 |
| **1920×1080** | **half** | **24** |

The camera is never the limit below 720p, and the GIL is not in the critical path. The capture is
decoupled from compute: a reader thread keeps only the newest frame, so a slow GPU drops frames
instead of building a growing lag. `dropped` in `GET /api/realtime/status` shows how many frames
were skipped, and `timings` breaks the per-frame cost into stages.
- The stream is plain MJPEG, so anything can consume it:

```
http://127.0.0.1:7860/api/stream.mjpg
```

| Client | How |
|---|---|
| Browser | open the URL directly |
| OBS | Источник → **Медиа** → uncheck «Локальный файл» → paste the URL |
| VLC | Медиа → Открыть URL |

Endpoints: `GET /api/cameras`, `POST /api/realtime/start`, `POST /api/realtime/stop`,
`GET /api/realtime/status`, `GET /api/stream.mjpg`.

Limits worth knowing: MJPEG carries no audio, only one camera runs at a time, and starting a
camera is refused while a file render is in progress (both compete for the same GPU).

---

## Devices

The compute device is selectable in the UI (Авто / GPU / CPU) and on the command line:

```bash
python adain_v4.py --device cpu --source in.mp4 --out out.mp4
```

`auto` uses CUDA when present and falls back to the CPU. Without an NVIDIA card everything still
works, just far slower — measured on the same 640×480 frame:

| Device | AdaIN | 4-minute clip |
|---|---|---|
| RTX 3080 Ti | ~30 fps | ~4 min |
| CPU (Ryzen, 12 threads) | **~1.5 fps** | **~80 min** |

When running on CPU, use a small `--batch` (1–2) and expect the camera feed to drop to a couple of
frames per second.

Threads are chosen per device: one on GPU (extra threads only spin on tiny ops) and up to eight on
CPU. The cap matters — measured at 640×480 on a 6c/12t Ryzen:

| Threads | fps |
|---|---|
| 1 | 0.4 |
| 4 | 1.2 |
| 6 | 1.4 |
| **8** | **1.6** |
| 12 | 1.6 |

Override with the `ADAIN_THREADS` environment variable if your CPU behaves differently.

**Intel integrated graphics are not supported.** PyTorch has no OpenCL or oneAPI backend for Intel
HD/UHD iGPUs on Windows, so there is nothing to run the convolutions on. The only real options are
NVIDIA CUDA or the CPU. Intel Arc cards can work through `torch.xpu`, but that needs a separate
PyTorch build and is untested here.

The encoder follows the same rule: `--encoder auto` picks `h264_nvenc` when this ffmpeg supports it
and `libx264` otherwise, so a machine without NVENC still produces output.

---

## Backends

The style model is pluggable. `backends.py` exposes one interface — frames in, frames out — and
the UI, the file renderer and the camera all pick a backend by name.

| Backend | Models | Cost (640×480) | Style source |
|---|---|---|---|
| `adain` | any image in `styles/` | ~13 ms | a reference picture |
| `faststyle` | `candy`, `mosaic`, `rain_princess`, `udnie` + your trained ones | ~8 ms | baked into the weights |
| `wct2` | any image in `styles/` | ~290 ms | a reference picture |

`faststyle` is the Johnson feed-forward network: one small net per style, ~6 MB, and no VGG in the
inference path, which is why it is faster. Its checkpoints ship with useless running statistics, so
`backends.py` rebuilds the network with batch normalisation and feeds it pixels in 0..255, as the
original repo does.

`wct2` (clovaai/WCT2, MIT) transfers per wavelet band with a whitening-colouring transform, which
holds edges better than AdaIN at the cost of an SVD per level. Use it for files, not for the camera.

```bash
python adain_v4.py --backend faststyle --style udnie --source in.mp4 --out out.mp4
python adain_v4.py --backend wct2 --style liquid --source in.mp4 --out out.mp4
```

Adding a backend is one class with `models()` and `stylize()`; register it in `BACKENDS`.

Only `faststyle` is trainable, and that is structural rather than a missing feature: its style is
baked into the weights, so a new style means a new network. `adain` and `wct2` derive the style from
the reference image at runtime, so adding a style there is just dropping a PNG into `styles/`.

### Training your own fast style

`train_faststyle.py` turns a style picture plus a set of content photos into a ~6 MB model that
then shows up in the UI automatically:

```bash
# bundled content set (90 CC0 photos, no video needed)
python train_faststyle.py --style styles/liquid.png --name liquid_fast --steps 2000
# content from a video
python train_faststyle.py --style styles/liquid.png --video den.mp4 --name liquid_fast --steps 2000
# or from a folder of images
python train_faststyle.py --style styles/liquid.png --content app/uploads --steps 2000
```

Training needs *content* (photos the network learns to keep the structure of), not the style — the
style comes from the reference picture. The default is `assets/content`, a set of 90 public-domain
photos from Wikimedia Commons (CC-Zero, see `assets/content/CREDITS.md`); the UI offers the same set
or the frames of the loaded video.

On a 3080 Ti it runs at ~19 iterations/s, so 2000 steps take about two minutes. Tips:

- `--style-weight` (default `2e3`) is the knob between content fidelity and style strength; the
  result inherits the reference's brightness, so a dark style gives a dark video;
- lower `--lr` to `1e-4` if the loss turns into `nan` (gradients are clipped, but a high rate still
  diverges on some styles);
- 1500–3000 steps is a good range; more only helps for a very detailed style.

**Not included:** AdaAttN and SANet. Both publish weights only through Google Drive and ship as
research repos rather than packages, so they cannot be fetched reproducibly.

---

## Styles

Six references ship with the repo:

| Style | Character |
|---|---|
| `brightkaleido` | bright, saturated, kaleidoscopic — keeps the source luminance |
| `brightfractal` | pale, high-key fractal wash |
| `liquid` | dark and very saturated, neon oil-on-water |
| `mandala` | dark, geometric, heavy on texture |
| `organic` | dark, purple/lime, organic filaments |
| `plasma` | darkest, electric magenta filaments |

Adding your own is just a file drop:

```bash
cp my_style.png styles/
python adain_v4.py --source in.mp4 --out out.mp4 --style my_style
```

What matters in a reference:

- **A dark reference darkens the whole video** — AdaIN copies luminance, not just hue.
- High saturation in the reference gives a more vivid result.
- Orientation does not matter; statistics are global.

To generate references with a local image model, `style_gen.py` asks an Unsloth Studio instance
(`http://127.0.0.1:8888`) for Qwen-Image renderings. It needs a bearer token:

```bash
export UNSLOTH_TOKEN=...        # or put the token in token.txt
python style_gen.py
```

---

## Comparing styles

Render a short preview, then put the source and stylized frames into two folders and run:

```bash
python metric.py ./frames_source ./frames_result
```

It reports flicker, colour drift, mean luminance and saturation. A good result keeps colour
drift **below** the source (AdaIN usually halves it) while raising saturation.

To run every style over one folder of frames:

```bash
python adain_multi.py --frames ./frames --alpha 0.9 --batch 12
```

Results land in `out_<style>/`.

---

## Resumable mode

`adain_v4.py` has no resume: an interruption means starting over. For long videos use
`adain_resume.py`, which writes PNG frames to `cache/` and skips finished ones:

```bash
python adain_resume.py --source input.mp4 --style brightkaleido --alpha 0.9 --batch 16
```

It stores the source path in `cache/source.txt` and clears the cache automatically when the
source changes. Output defaults to `<source name>_<style>.mp4` next to the input.

---

## How it works

1. ffmpeg decodes the clip and pipes raw `rgb24` frames into the process.
2. Frames are batched on the GPU in fp16, pushed through VGG-19 up to `relu4_1`.
3. AdaIN rewrites the feature statistics (mean/std per channel) with those of the style image.
4. `alpha` blends the stylized features back toward the content features.
5. The decoder maps features to RGB and the frames are piped into a second ffmpeg with NVENC.

Measured on RTX 3080 Ti 20 GB:

| Resolution | fps | 4-minute clip |
|---|---|---|
| 540×720 | 45.8 | ~2.7 min |
| 1080×1440 | 15.6 | ~8 min |
| 1080×1440 (naive PNG path) | 1.4 | ~80 min |

Notes from profiling, if you plan to change the code:

- `channels_last` **hurts** this network — 9.9 fps versus 19.5 without it.
- Windows anonymous pipes cap at ~73 MB/s with per-frame reads and ~102 MB/s with 16-frame reads.
  Hence `--read-frames 16`.
- The encoder is never the bottleneck: x264 medium, ultrafast and NVENC all hit the same wall.
- Pure h264 decode runs above 1000 fps, so the CPU is nearly idle here.

---

## Troubleshooting

**`torch.cuda.OutOfMemoryError`** — lower `--batch`. The script halves it automatically, but
setting the right value up front is faster.

**Low fps with a jagged utilisation graph** — check `--read-frames`; reading one frame at a time
bottles the pipe at 73 MB/s.

**Output is a few pixels wider** — VGG divides by 8 with `ceil()`, so a size that is not a
multiple of 8 gets rounded up (564 → 568). Resize the source to a multiple of 8, or crop.

**Faces and text smear** — `alpha` too high. Try 0.6–0.7: structure survives, style still reads.

---

## Limitations

AdaIN transfers **low-level statistics** — colour, contrast, brush character. It does not
understand the scene, cannot add objects, and will smear fine text or thin lines. For content
changes (remove an object, replace a person) you need a diffusion video model instead.

---

## Credits

- AdaIN: *Arbitrary Style Transfer in Real-time with Adaptive Instance Normalization*,
  Huang & Belongie, ICCV 2017.
- Pretrained decoder: [Impasto-Lab/AdaIN](https://github.com/Impasto-Lab/AdaIN).
- Normalised VGG-19 weights: [Curise/FreestyleRet](https://huggingface.co/Curise/FreestyleRet).

## License

MIT — see [LICENSE](LICENSE).
