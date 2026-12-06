import time

import httpx

BASE = "http://127.0.0.1:7860"
r = httpx.post(BASE + "/api/train", timeout=60, json={
    "style": "brightkaleido", "name": "api_bundled", "content": "bundled", "steps": 100,
})
print("start", r.status_code, r.text[:120])
if r.status_code != 200:
    raise SystemExit(1)
jid = r.json()["job_id"]
for _ in range(150):
    j = httpx.get(f"{BASE}/api/jobs/{jid}", timeout=30).json()
    if j["status"] != "running":
        print("final", j["status"], "step", j.get("step"), "loss", j.get("loss"), "err", j.get("error"))
        break
    time.sleep(2)
models = next(b for b in httpx.get(BASE + "/api/backends", timeout=30).json()["backends"]
              if b["id"] == "faststyle")["models"]
print("api_bundled present:", "api_bundled" in models)
