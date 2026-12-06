"""Start the local server and open it in a chromeless app window (Edge/Chrome --app).

The server lives in this process; it stops when the app window is closed, so closing the window
is enough to shut everything down. If a server is already running on the port, the launcher only
opens a window to it.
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


def window_alive() -> bool:
    """True while a browser process owns our dedicated profile directory."""
    try:
        import psutil
    except ImportError:
        return True
    marker = str(PROFILE)
    for proc in psutil.process_iter(["name", "cmdline"]):
        try:
            name = (proc.info["name"] or "").lower()
            if not name.startswith(("msedge", "chrome", "chromium")):
                continue
            if marker in " ".join(proc.info["cmdline"] or []):
                return True
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return False


def open_window() -> None:
    browser = find_browser()
    if not browser:
        print(f"no Edge/Chrome found, opening the default browser: {URL}")
        webbrowser.open(URL)
        input("press Enter to stop the server\n")
        return

    print(f"opening {URL} in {Path(browser).name}")
    subprocess.Popen([
        browser,
        f"--app={URL}",
        "--window-size=1500,950",
        f"--user-data-dir={PROFILE}",
        "--no-first-run",
        "--no-default-browser-check",
    ])

    # the spawned process may hand off to an already running browser and exit at once,
    # so presence is detected through the profile directory instead of the pid
    grace = time.time() + 30
    while True:
        time.sleep(3)
        if window_alive():
            grace = time.time() + 10**9
        elif time.time() > grace:
            print("window closed")
            return


def main() -> None:
    if port_open(HOST, PORT):
        print(f"server already running on {URL}")
        open_window()
        return

    import server  # imported here so a missing dependency fails with a clean message

    config = uvicorn.Config(server.app, host=HOST, port=PORT, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run)
    thread.start()

    for _ in range(120):
        if port_open(HOST, PORT):
            break
        time.sleep(0.25)
    else:
        raise SystemExit("server did not start")

    try:
        open_window()
    except KeyboardInterrupt:
        pass

    print("stopping server")
    server.should_exit = True
    thread.join(timeout=10)


if __name__ == "__main__":
    main()
