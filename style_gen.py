import json, os, pathlib, sys, time, urllib.request, urllib.error

ROOT = pathlib.Path(__file__).resolve().parent
TOKEN = os.environ.get("UNSLOTH_TOKEN", "").strip()
TOKEN_FILE = ROOT / "token.txt"
if not TOKEN and TOKEN_FILE.is_file():
    TOKEN = TOKEN_FILE.read_text(encoding="utf-8").strip()
if not TOKEN:
    sys.exit("no token: set UNSLOTH_TOKEN or put one in token.txt")
BASE = "http://127.0.0.1:8888"
OUT = ROOT / "styles"
OUT.mkdir(parents=True, exist_ok=True)


def call(path, payload=None, timeout=900):
    req = urllib.request.Request(BASE + path, method="POST" if payload is not None else "GET")
    req.add_header("Authorization", "Bearer " + TOKEN)
    body = None
    if payload is not None:
        body = json.dumps(payload).encode()
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, body, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()
    except Exception as e:
        return -1, str(e)


STYLES = {
    "brightkaleido": "bright kaleidoscope of neon fractals, hot magenta cyan lime and yellow, glowing edges, high key, saturated, tileable pattern",
    "brightfractal": "seamless bright psychedelic fractal pattern, neon rainbow spirals on white background, high key lighting, vivid saturated, intricate detail, poster art",
    "mandala": "infinite fractal mandala, DMT hyperspace, kaleidoscopic sacred geometry, neon cyan magenta gold, intricate recursive detail, glowing, vivid",
    "liquid": "psychedelic liquid light show, swirling neon oil on water, acid rainbow swirls, 1960s psychedelic poster art, high contrast, vivid",
    "organic": "organic psychedelic vision, glowing neural web, fractal tentacles, iridescent membranes, deep purple lime and orange, visionary art",
    "plasma": "high voltage neon plasma filaments, electric fractal discharge, glowing branching edges, magenta and cyan on dark violet, macro detail",
}

print("loading image model", flush=True)
code, body = call("/api/inference/images/load", {
    "model_path": "unsloth/Qwen-Image-2.1-Turbo-GGUF",
    "gguf_filename": "qwen-image-2.1-turbo-Q4_K_M.gguf",
    "model_kind": "gguf",
})
print("load", code, flush=True)

for i in range(60):
    time.sleep(3)
    c, st = call("/api/inference/images/status")
    if isinstance(st, dict) and st.get("loaded"):
        print("loaded:", st.get("repo_id"), st.get("family"), flush=True)
        break
else:
    sys.exit("model did not load")

for name, prompt in STYLES.items():
    t0 = time.time()
    code, body = call("/api/inference/images/generate", {
        "prompt": prompt,
        "negative_prompt": "blurry, low quality, text, watermark, dull colors",
        "width": 512,
        "height": 512,
        "steps": 8,
        "guidance": 1,
        "seed": 4242,
    })
    if code != 200:
        print(name, "FAIL", code, str(body)[:300], flush=True)
        continue
    img = body["images"][0]
    req = urllib.request.Request(BASE + img["url"])
    req.add_header("Authorization", "Bearer " + TOKEN)
    with urllib.request.urlopen(req, timeout=120) as r:
        (OUT / f"{name}.png").write_bytes(r.read())
    print(f"{name} ok {time.time()-t0:.1f}s", flush=True)

print("done")
