"""Training must release the GPU lock too."""

import time

import httpx

BASE = "http://127.0.0.1:7860"

r = httpx.post(BASE + "/api/train", timeout=60, json={
    "style": "brightkaleido", "name": "lock_test", "content": "bundled", "steps": 80,
})
print("train:", r.status_code, r.text[:80])
jid = r.json()["job_id"]
for _ in range(120):
    j = httpx.get(f"{BASE}/api/jobs/{jid}", timeout=30).json()
    if j["status"] != "running":
        print("train final:", j["status"])
        break
    time.sleep(1)

print("health:", httpx.get(BASE + "/api/health", timeout=30).json())
cam = httpx.get(BASE + "/api/cameras", timeout=30).json()["cameras"][0]
r = httpx.post(BASE + "/api/realtime/start", timeout=180, json={
    "camera": cam, "backend": "adain", "style": "brightkaleido", "width": 480, "height": 360,
})
print("camera after training:", r.status_code, r.text[:80])
httpx.post(BASE + "/api/realtime/stop", timeout=30)
