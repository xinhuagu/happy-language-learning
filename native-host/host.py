"""Native messaging host for the Happy English Learning browser extension.

The browser starts this for each click, sends one message {"url": ...} and reads one reply. It starts
the player server when it isn't running, then queues the video through the server's own API.
Standard library only.
"""
import json
import os
import re
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PORT = 8765
BASE = f"http://127.0.0.1:{PORT}"
LOG = Path(__file__).resolve().parent / "server.log"
HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never through a system proxy


def server_state():
    """'up' when our server answers, 'down' when nothing listens, 'other' when something else has the port."""
    try:
        with HTTP.open(f"{BASE}/api/jobs", timeout=2) as r:
            return "up" if isinstance(json.load(r), list) else "other"
    except urllib.error.HTTPError:
        return "other"
    except ValueError:
        return "other"
    except OSError:
        return "down"


def start_server():
    """Launch `hel.py serve` so that it outlives this process and shows no console window."""
    cmd = [sys.executable, str(ROOT / "hel.py"), "serve", "--no-browser", "--port", str(PORT)]
    with open(LOG, "ab") as log:
        opts = dict(cwd=ROOT, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                    env=dict(os.environ, PYTHONUNBUFFERED="1"))
        if sys.platform != "win32":
            subprocess.Popen(cmd, start_new_session=True, **opts)
            return
        flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
        try:  # leave the browser's job object, or the server dies with this host
            subprocess.Popen(cmd, creationflags=flags | subprocess.CREATE_BREAKAWAY_FROM_JOB, **opts)
        except OSError:  # the job doesn't allow breaking away
            subprocess.Popen(cmd, creationflags=flags, **opts)


def check(url):
    """Whether a YouTube video is already in the library or being processed. Never starts the server."""
    m = re.search(r"[?&]v=([A-Za-z0-9_-]{11})", url)
    if not m:
        return {"ok": True, "state": "none"}
    try:
        with HTTP.open(f"{BASE}/api/jobs", timeout=1) as r:
            jobs = json.load(r)
        if any(m[1] in j["path"] and j["state"] in ("queued", "running") for j in jobs):
            return {"ok": True, "state": "busy"}
    except (OSError, ValueError, KeyError, TypeError):
        pass  # server not running: the library folder still tells what is finished
    done = (ROOT / "data" / f"yt-{m[1]}" / "data.json").is_file()
    return {"ok": True, "state": "done" if done else "none"}


def ensure_server():
    """Make sure the player server is running, starting it when it is not."""
    state = server_state()
    if state == "other":
        return {"ok": False, "error": "port busy"}
    if state == "up":
        return {"ok": True, "started": False}
    start_server()
    deadline = time.time() + 40
    while server_state() != "up":
        if time.time() > deadline:
            return {"ok": False, "error": "start failed"}
        time.sleep(0.3)
    return {"ok": True, "started": True}


def handle(msg):
    if "check" in msg:
        return check(str(msg["check"]))
    server = ensure_server()
    if "ensure" in msg or not server["ok"]:  # streaming mode only needs the server; the extension talks to it directly
        return server
    url, started = msg.get("url"), server["started"]
    req = urllib.request.Request(f"{BASE}/api/add", json.dumps({"url": url}).encode(),
                                 {"Content-Type": "application/json"})
    try:
        with HTTP.open(req, timeout=15) as r:
            return {"ok": True, "started": started, "job": json.load(r)}
    except urllib.error.HTTPError as e:
        try:
            error = json.load(e).get("error", f"HTTP {e.code}")
        except ValueError:
            error = f"HTTP {e.code}"
        return {"ok": False, "started": started, "error": error}


def main():
    raw = sys.stdin.buffer.read(4)
    if len(raw) < 4:
        return
    msg = json.loads(sys.stdin.buffer.read(struct.unpack("<I", raw)[0]))
    try:
        reply = handle(msg)
    except Exception as e:
        reply = {"ok": False, "error": f"{type(e).__name__}: {e}"}
    out = json.dumps(reply).encode()
    sys.stdout.buffer.write(struct.pack("<I", len(out)) + out)
    sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
