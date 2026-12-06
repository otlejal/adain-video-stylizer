"""Does thread count change CPU inference speed for these networks?"""

import time

import torch

import backends

x = torch.rand(1, 3, 480, 640)
device = torch.device("cpu")

for name in ("adain", "faststyle"):
    print(f"--- {name} ---")
    for threads in (1, 2, 4, 8, 12):
        torch.set_num_threads(threads)
        backends._instances.clear()
        backend = backends.BACKENDS[name](device, half=False)
        model = backend.models()[0].name
        backend.stylize(x, model, 0.9)  # warm up
        t0 = time.perf_counter()
        for _ in range(3):
            backend.stylize(x, model, 0.9)
        ms = (time.perf_counter() - t0) / 3 * 1000
        print(f"  threads {threads:2d}: {ms:7.1f} ms  -> {1000/ms:5.1f} fps")
