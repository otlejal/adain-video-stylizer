"""Start the local server and open it in a chromeless app window (Edge/Chrome --app).

No extra dependency: WebView2 ships with Windows, and a browser in --app mode looks like a
native window without an address bar.
"""

from __future__ import annotations

import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

import uvicorn

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

HOST = "127.0.0.1"
PORT = 7860
URL = f"http://{HOST}:{PORT}"
PROFILE = HERE / ".browser-profile"

BROWSERS = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    "/usr/bin/google-chrome",
    "/usr/bin/chromium",
]


def port_open(host: str, port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.25)
        return s.connect_ex((host, port)) == 0


def find_browser() -> str | None:
    for path in BROWSERS:
        if Path(path).is_file():
            return path
    return None


def main() -> None:
    if port_open(HOST, PORT):
        print(f"server already running on {URL}")
    else:
        config = uvicorn.Config("server:app", host=HOST, port=PORT, log_level="warning")
        server = uvicorn.Server(config)
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        for _ in range(120):
            if port_open(HOST, PORT):
                break
            time.sleep(0.25)
        else:
            raise SystemExit("server did not start")

    browser = find_browser()
    if not browser:
        print(f"no Edge/Chrome found, opening default browser: {URL}")
        webbrowser.open(URL)
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            return

    print(f"opening {URL} in {Path(browser).name}")
    proc = subprocess.Popen([
        browser,
        f"--app={URL}",
        "--window-size=1500,950",
        f"--user-data-dir={PROFILE}",
        "--no-first-run",
        "--no-default-browser-check",
    ])
    try:
        proc.wait()
    except KeyboardInterrupt:
        proc.terminate()


if __name__ == "__main__":
    main()
