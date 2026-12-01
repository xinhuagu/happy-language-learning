"""Happy English Learning: the local server behind the browser extension.

  uv run hel.py serve      answer the extension (it is started by the extension when it is not running)

The extension shows bilingual subtitles and a word list over the player of a streaming site. It hands
the site's subtitles to this server, which has the lines translated and their words picked, and keeps
the viewer's marks on words. The page at / lists those marks.
"""
import argparse
import json
import sys
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import learning
import stream

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
WEB = ROOT / "web"

STREAM = None  # stream.Store while the server runs
MARKS = None  # learning.Marks while the server runs
EXTENSION_ORIGIN = "chrome-extension://ejplffnkhjbhhckfgadbaknkpdapknmp"  # fixed by "key" in extension/manifest.json
MAX_STREAM_BODY = 8 * 2**20  # the subtitle files of a long film come to well under 1 MB


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def send_bytes(self, body, ctype, status=200):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def local_only(self, extension=False):
        """Refuse requests that don't address this server by its loopback name (DNS rebinding) or that
        come from another site's page. The extension's calls come
        from its background page, so those also accept its origin."""
        host = self.headers.get("Host", "").rsplit(":", 1)[0]
        origin = self.headers.get("Origin")
        ok = host in ("127.0.0.1", "localhost") and (origin is None or urlparse(origin).hostname in ("127.0.0.1", "localhost")
                                                     or extension and origin == EXTENSION_ORIGIN)
        if not ok:
            self.send_bytes(b"forbidden", "text/plain", 403)
        return ok

    def send_json(self, obj, status=200):
        self.send_bytes(json.dumps(obj, ensure_ascii=False).encode(), "application/json", status)

    def stream_api(self):
        """Streaming mode: the extension registers a video's subtitles (open), then keeps saying which
        lines it is about to need and collects the ones that are ready (sync). A word-list mark (vote)
        comes from the same page."""
        if not self.local_only(extension=True):
            return
        if self.path not in ("/api/stream/open", "/api/stream/sync", "/api/words/vote") or STREAM is None or MARKS is None:
            return self.send_bytes(b"not found", "text/plain", 404)
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_STREAM_BODY:
                self.close_connection = True  # the body is left unread
                return self.send_json({"error": "too large"}, 413)
            body = json.loads(self.rfile.read(length))
            if self.path == "/api/words/vote":
                # the viewer marked a word in the list: worth learning ("up"), too easy ("down"), or took the mark back
                source = body.get("source", "")
                if not isinstance(source, str) or len(source) > 120:
                    raise ValueError("source")
                MARKS.set(body["head"], body["vote"], body.get("pos"), body.get("zh"), source)
                return self.send_json({"votes": MARKS.votes()})
            site, vid = body.get("site"), body.get("id")
            if site not in stream.SITES or not stream.valid_id(vid):
                raise ValueError("site or id")  # the id names a folder
            if self.path == "/api/stream/open":
                title, en, zh, heard = body.get("title") or "", body["en"], body.get("zh"), body.get("heard")
                if not isinstance(title, str) or not isinstance(en, str) or not all(x is None or isinstance(x, str) for x in (zh, heard)):
                    raise ValueError("types")
                reply = dict(STREAM.open(site, vid, title, en, zh, heard, auto=body.get("auto") is True), votes=MARKS.votes())
            else:
                span = [body[k] for k in ("start", "end", "since")]
                if any(type(n) is not int for n in span):
                    raise ValueError("types")
                reply = STREAM.sync(site, vid, *span)
                if reply is None:  # never opened, or opened before this folder was deleted: the page opens it again
                    return self.send_json({"error": "unknown"}, 404)
        except (ValueError, KeyError, TypeError, AttributeError):  # AttributeError: the body is JSON but not an object
            return self.send_json({"error": "bad request"}, 400)
        self.send_json(reply)

    def do_POST(self):
        if self.path.startswith(("/api/stream/", "/api/words/")):
            return self.stream_api()
        if self.local_only():
            self.send_bytes(b"not found", "text/plain", 404)

    def do_GET(self):
        if not self.local_only():
            return
        path = urlparse(self.path).path
        if path == "/":
            return self.send_bytes((WEB / "index.html").read_bytes(), "text/html; charset=utf-8")
        if path == "/api/health":  # how the native host tells this server from another program on the port
            return self.send_json({"app": "happy-english"})
        if path == "/api/words" and MARKS is not None:
            return self.send_json({"words": MARKS.listing()})
        self.send_bytes(b"not found", "text/plain", 404)


def make_stream(data_dir, marks, **kw):
    """The store for streamed videos, wired to the word marks: marked-too-easy words are not handed out,
    and the marks go into every request to Claude as examples of the learner's level."""
    return stream.Store(data_dir, hidden=marks.hidden, level=lambda: learning.level_note(marks.examples()), **kw)


def cmd_serve(a):
    global STREAM, MARKS
    DATA.mkdir(exist_ok=True)
    MARKS = learning.Marks(DATA / "word-feedback.json")
    STREAM = make_stream(DATA, MARKS)
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), Handler)
    url = f"http://127.0.0.1:{a.port}/"
    print(f"Happy English Learning: {url}   (Ctrl+C to stop)")
    if not a.no_browser:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


def main():
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(description="Happy English Learning")
    sub = p.add_subparsers(dest="cmd", required=True)
    sv = sub.add_parser("serve", help="run the server the extension talks to")
    sv.add_argument("--port", type=int, default=8765)
    sv.add_argument("--no-browser", action="store_true")
    sv.set_defaults(fn=cmd_serve)
    a = p.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
