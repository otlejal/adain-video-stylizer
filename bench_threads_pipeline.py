"""Measure the real pipeline throughput on CPU for a few thread counts."""

import os
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent
PY = sys.executable
SRC = ROOT / "app" / "outputs" / "testsrc.mp4"

for threads in (1, 4, 6, 8, 12):
    env = {**os.environ, "ADAIN_THREADS": str(threads)}
    out = ROOT / "app" / "outputs" / f"threads_{threads}.mp4"
    res = subprocess.run([
        PY, str(ROOT / "adain_v4.py"), "--source", str(SRC), "--out", str(out),
        "--device", "cpu", "--width", "640", "--height", "480",
        "--batch", "1", "--max-frames", "8",
    ], capture_output=True, text=True, env=env)
    match = re.search(r"= ([\d.]+) fps", res.stdout or "")
    print(f"threads {threads:2d}: {match.group(1) + ' fps' if match else 'failed'}")
