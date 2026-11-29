import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

import hel
import netflix
from test_netflix_store import ttml

EXT = "chrome-extension://ejplffnkhjbhhckfgadbaknkpdapknmp"
HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))
BASE = []


@pytest.fixture
def server(tmp_path, monkeypatch):
    def fake(cues, start, count, title, model, reference="", note=""):
        return {i: {"i": i, "zh": f"译{i}", "items": []} for i in range(start, start + count)}

    monkeypatch.setattr(hel, "NETFLIX", netflix.Store(tmp_path, annotate=fake, run=lambda fn: fn()))
    monkeypatch.setattr(hel, "FEEDBACK", netflix.Feedback(tmp_path / "word-feedback.json"))
    srv = ThreadingHTTPServer(("127.0.0.1", 0), hel.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    BASE[:] = [f"http://127.0.0.1:{srv.server_address[1]}"]
    yield
    srv.shutdown()
    srv.server_close()


def post_raw(path, data, origin=None, host=None, content_length=None):
    headers = {"Content-Type": "application/json"}
    if origin:
        headers["Origin"] = origin
    if host:
        headers["Host"] = host
    if content_length:
        headers["Content-Length"] = str(content_length)  # claimed, not sent
    try:
        with HTTP.open(urllib.request.Request(BASE[0] + path, data, headers), timeout=10) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        raw = e.read()
        return e.code, json.loads(raw) if raw.startswith(b"{") else raw.decode()


def post(path, body, origin=None, host=None):
    return post_raw(path, json.dumps(body).encode(), origin, host)


def test_roundtrip(server):
    s, r = post("/api/netflix/open", {"id": "123", "title": "T", "en": ttml(20), "zh": None}, origin=EXT)
    assert s == 200 and len(r["cues"]) == 20
    s, r = post("/api/netflix/sync", {"id": "123", "start": 0, "end": 20, "since": 0}, origin=EXT)
    assert s == 200 and r["error"] is None
    s, r = post("/api/netflix/sync", {"id": "123", "start": 0, "end": 20, "since": 0}, origin=EXT)
    assert len(r["lines"]) == 20


def test_origin_rules(server):
    body = {"id": "123", "start": 0, "end": 1, "since": 0}
    assert post("/api/netflix/sync", body, origin="https://www.netflix.com")[0] == 403
    assert post("/api/netflix/sync", body, origin=EXT, host="evil.example")[0] == 403
    assert post("/api/add", {"url": "https://example.com/v"}, origin=EXT)[0] == 403      # extension origin only on Netflix paths
    assert post("/api/netflix/sync", {"id": "999", "start": 0, "end": 1, "since": 0})[0] == 404   # no Origin header: local tool


def test_bad_requests(server):
    for body in ({"id": "../x", "title": "T", "en": ttml(2)}, {"id": "1", "title": "T"}, {"id": "1", "title": "T", "en": "not xml"}):
        assert post("/api/netflix/open", body, origin=EXT) == (400, {"error": "bad request"})
    assert post("/api/netflix/sync", {"id": "1", "start": "a", "end": 1, "since": 0}, origin=EXT)[0] == 400
    assert post_raw("/api/netflix/open", b"{", origin=EXT)[0] == 400
    assert post_raw("/api/netflix/open", b"x", origin=EXT, content_length=9 * 2**20)[0] == 413


def test_votes(server):
    vote = {"head": "Call off", "vote": "up", "pos": "phr. v.", "zh": "x", "id": "123"}
    assert post("/api/netflix/vote", vote, origin=EXT) == (200, {"votes": {"call off": "up"}})
    s, r = post("/api/netflix/open", {"id": "123", "title": "T", "en": ttml(3), "zh": None}, origin=EXT)
    assert r["votes"] == {"call off": "up"}                                   # shown again in every later episode
    assert post("/api/netflix/vote", {"head": "call off", "vote": None}, origin=EXT) == (200, {"votes": {}})
    assert post("/api/netflix/vote", {"head": "x", "vote": "sideways"}, origin=EXT) == (400, {"error": "bad request"})
    assert post("/api/netflix/vote", {"vote": "up"}, origin=EXT)[0] == 400
    assert post("/api/netflix/vote", {"head": "x", "vote": "up"}, origin="https://www.netflix.com")[0] == 403
