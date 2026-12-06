"""How many frames per second does ffmpeg deliver for a given dshow setup?

Writes raw frames to a file instead of a pipe, so a stuck device can never hang the test.
"""

import pathlib
import subprocess
import time

W, H = 640, 480
FB = W * H * 3
SECONDS = 4
CAM = "UGREEN camera 2K"
OUT = pathlib.Path(r"C:\Users\otlejal\AppData\Local\Temp\opencode\probe.raw")

variants = {
    "no cap (as before)": ["-f", "dshow", "-rtbufsize", "16M",
                           "-i", f"video={CAM}", "-vf", f"scale={W}:{H}"],
    "fps=30 filter": ["-f", "dshow", "-rtbufsize", "16M",
                      "-i", f"video={CAM}", "-vf", f"fps=30,scale={W}:{H}"],
    "device framerate 30": ["-f", "dshow", "-rtbufsize", "16M",
                            "-framerate", "30", "-i", f"video={CAM}",
                            "-vf", f"scale={W}:{H}"],
}

for label, args in variants.items():
    if OUT.exists():
        OUT.unlink()
    cmd = ["ffmpeg", "-v", "error", "-y", *args,
           "-t", str(SECONDS), "-f", "rawvideo", "-pix_fmt", "rgb24", str(OUT)]
    t0 = time.time()
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=40)
        err = (res.stderr or "").strip().splitlines()
        size = OUT.stat().st_size if OUT.exists() else 0
        frames = size // FB
        print(f"{label:22} {frames:3d} frames, {frames/SECONDS:5.1f} fps"
              + (f"   [{err[-1][:60]}]" if err else ""))
    except subprocess.TimeoutExpired:
        print(f"{label:22} TIMEOUT (device busy?)")
    finally:
        if OUT.exists():
            OUT.unlink()
