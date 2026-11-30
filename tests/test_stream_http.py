import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

import hel
import learning
import stream
from test_stream_store import ttml

EXT = "chrome-extension://ejplffnkhjbhhckfgadbaknkpdapknmp"
HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))
BASE = []


@pytest.fixture
def server(tmp_path, monkeypatch):
    def fake(cues, start, count, title, model, reference="", note="", level=""):
        return {i: {"i": i, "zh": f"译{i}", "items": []} for i in range(start, start + count)}

    marks = learning.Marks(tmp_path / "word-feedback.json")
    monkeypatch.setattr(hel, "STREAM", hel.make_stream(tmp_path, marks, annotate=fake, run=lambda fn: fn()))
    monkeypatch.setattr(hel, "MARKS", marks)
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
    s, r = post("/api/stream/open", {"site": "nf", "id": "123", "title": "T", "en": ttml(20), "zh": None}, origin=EXT)
    assert s == 200 and len(r["cues"]) == 20
    s, r = post("/api/stream/sync", {"site": "nf", "id": "123", "start": 0, "end": 20, "since": 0}, origin=EXT)
    assert s == 200 and r["error"] is None
    s, r = post("/api/stream/sync", {"site": "nf", "id": "123", "start": 0, "end": 20, "since": 0}, origin=EXT)
    assert len(r["lines"]) == 20


def test_origin_rules(server):
    body = {"site": "nf", "id": "123", "start": 0, "end": 1, "since": 0}
    assert post("/api/stream/sync", body, origin="https://www.netflix.com")[0] == 403
    assert post("/api/stream/sync", body, origin=EXT, host="evil.example")[0] == 403
    assert post("/api/add", {"url": "https://example.com/v"}, origin=EXT)[0] == 403      # extension origin only on the extension's paths
    assert post("/api/stream/sync", {"site": "nf", "id": "999", "start": 0, "end": 1, "since": 0})[0] == 404   # no Origin header: local tool


def test_bad_requests(server):
    for body in ({"site": "nf", "id": "../x", "title": "T", "en": ttml(2)}, {"site": "nf", "id": "1", "title": "T"}, {"site": "nf", "id": "1", "title": "T", "en": "not xml"}):
        assert post("/api/stream/open", body, origin=EXT) == (400, {"error": "bad request"})
    assert post("/api/stream/sync", {"site": "nf", "id": "1", "start": "a\\b", "end": 1, "since": 0}, origin=EXT)[0] == 400
    assert post_raw("/api/stream/open", b"{", origin=EXT)[0] == 400
    assert post_raw("/api/stream/open", b"x", origin=EXT, content_length=9 * 2**20)[0] == 413


def test_votes(server):
    vote = {"head": "Call off", "vote": "up", "pos": "phr. v.", "zh": "x", "source": "nf-123"}
    assert post("/api/words/vote", vote, origin=EXT) == (200, {"votes": {"call off": "up"}})
    s, r = post("/api/stream/open", {"site": "nf", "id": "123", "title": "T", "en": ttml(3), "zh": None}, origin=EXT)
    assert r["votes"] == {"call off": "up"}                                   # shown again in every later episode
    assert post("/api/words/vote", {"head": "call off", "vote": None}, origin=EXT) == (200, {"votes": {}})
    assert post("/api/words/vote", {"head": "x", "vote": "sideways"}, origin=EXT) == (400, {"error": "bad request"})
    assert post("/api/words/vote", {"vote": "up"}, origin=EXT)[0] == 400
    assert post("/api/words/vote", {"head": "x", "vote": "up"}, origin="https://www.netflix.com")[0] == 403


def test_marks_reach_the_store(server, tmp_path, monkeypatch):
    levels = []

    def fake(cues, start, count, title, model, reference="", note="", level=""):
        levels.append(level)
        return {i: {"i": i, "zh": f"译{i}", "items": [{"text": cues[i]["words"][0], "head": "Kedgeree", "pos": "n.", "ipa": "", "zh": "x"}]}
                for i in range(start, start + count)}

    monkeypatch.setattr(hel, "STREAM", hel.make_stream(tmp_path, hel.MARKS, annotate=fake, run=lambda fn: fn()))
    post("/api/stream/open", {"site": "nf", "id": "123", "title": "T", "en": ttml(3), "zh": None}, origin=EXT)
    sync = {"site": "nf", "id": "123", "start": 0, "end": 3, "since": 0}
    assert post("/api/stream/sync", sync, origin=EXT)[0] == 200                 # nothing marked yet: the word is handed out
    assert post("/api/stream/sync", sync, origin=EXT)[1]["lines"][0]["items"][0]["head"] == "Kedgeree"
    assert levels and levels[-1] == ""
    assert post("/api/words/vote", {"head": "kedgeree", "vote": "down"}, origin=EXT)[0] == 200
    assert post("/api/words/vote", {"head": "Fancy", "vote": "up"}, origin=EXT)[0] == 200
    assert post("/api/stream/sync", sync, origin=EXT)[1]["lines"][0]["items"] == []   # (a) hidden in the next reply
    post("/api/stream/open", {"site": "nf", "id": "456", "title": "U", "en": ttml(3), "zh": None}, origin=EXT)
    post("/api/stream/sync", dict(sync, id="456"), origin=EXT)
    assert "kedgeree" in levels[-1] and "Fancy" in levels[-1]                   # (b) in the prompt's level block


def test_body_that_is_not_an_object_is_a_bad_request(server):
    for raw in (b"[1]", b'"x"', b"5", b"null"):
        for path in ("/api/stream/open", "/api/stream/sync", "/api/words/vote"):
            assert post_raw(path, raw, origin=EXT) == (400, {"error": "bad request"})


def test_votes_take_source_as_given(server):
    ok = {"head": "x", "vote": "up"}
    assert post("/api/words/vote", ok, origin=EXT)[0] == 200                       # no source at all
    assert post("/api/words/vote", dict(ok, source=""), origin=EXT)[0] == 200
    assert post("/api/words/vote", dict(ok, source="s" * 120), origin=EXT)[0] == 200
    assert post("/api/words/vote", dict(ok, source="s" * 121), origin=EXT)[0] == 400
    assert post("/api/words/vote", dict(ok, source=5), origin=EXT)[0] == 400
    assert post("/api/words/vote", dict(ok, source=0), origin=EXT)[0] == 400       # falsy, but not a string
    assert post("/api/words/vote", dict(ok, source=[]), origin=EXT)[0] == 400


@pytest.mark.parametrize("vid", ["..", "a/b", "", "x" * 81, ".x", "a\\b"])
def test_ids_that_are_not_folder_names_are_refused(server, tmp_path, vid):
    before = sorted(tmp_path.iterdir())
    body = {"site": "nf", "id": vid, "title": "T", "en": ttml(2), "zh": None}
    assert post("/api/stream/open", body, origin=EXT) == (400, {"error": "bad request"})
    assert post("/api/stream/sync", {"site": "nf", "id": vid, "start": 0, "end": 1, "since": 0}, origin=EXT)[0] == 400
    assert sorted(tmp_path.iterdir()) == before


def test_unknown_site_is_refused(server, tmp_path):
    body = {"site": "xx", "id": "123", "title": "T", "en": ttml(2), "zh": None}
    assert post("/api/stream/open", body, origin=EXT)[0] == 400
    assert post("/api/stream/sync", {"site": "xx", "id": "123", "start": 0, "end": 1, "since": 0}, origin=EXT)[0] == 400
    assert not [p for p in tmp_path.iterdir() if p.is_dir()]   # no folder was made for it


def test_prime_style_id_is_accepted(server, tmp_path):
    vid = "0G0P6ZAGVW8MMVO6FNEERP69UK"
    s, r = post("/api/stream/open", {"site": "pv", "id": vid, "title": "T", "en": ttml(3), "zh": None}, origin=EXT)
    assert s == 200 and len(r["cues"]) == 3 and (tmp_path / f"pv-{vid}").is_dir()


def test_old_netflix_paths_are_gone(server):
    for path in ("open", "sync", "vote"):
        assert post(f"/api/netflix/{path}", {"id": "123"})[0] == 404


def get(path, origin=None, host=None):
    headers = {}
    if origin:
        headers["Origin"] = origin
    if host:
        headers["Host"] = host
    try:
        with HTTP.open(urllib.request.Request(BASE[0] + path, headers=headers), timeout=10) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def test_data_endpoint_leaves_out_marked_words_and_says_the_votes(server, tmp_path, monkeypatch):
    monkeypatch.setattr(hel, "DATA", tmp_path)
    (tmp_path / "v1").mkdir()
    data = {"id": "v1", "title": "T", "entries": [{"head": "Easy", "count": 1}, {"head": "hard", "count": 1}],
            "cues": [{"s": 0, "items": [{"a": 0, "b": 0, "e": 0, "n": 0}, {"a": 1, "b": 1, "e": 1, "n": 0}]}]}
    raw = json.dumps(data)
    (tmp_path / "v1" / "data.json").write_text(raw, "utf-8")
    (tmp_path / "v2").mkdir()
    (tmp_path / "v2" / "data.json").write_text("{broken", "utf-8")
    assert post("/api/words/vote", {"head": "easy", "vote": "down"}, origin=EXT)[0] == 200
    s, r = get("/api/data/v1")
    assert s == 200 and [e["head"] for e in r["entries"]] == ["hard"] and r["cues"][0]["items"] == [{"a": 1, "b": 1, "e": 0, "n": 0}]
    assert r["votes"] == {"easy": "down"}
    assert (tmp_path / "v1" / "data.json").read_text("utf-8") == raw
    post("/api/words/vote", {"head": "easy", "vote": None}, origin=EXT)
    assert [e["head"] for e in get("/api/data/v1")[1]["entries"]] == ["Easy", "hard"]
    with HTTP.open(BASE[0] + "/api/data/v2") as r:       # unreadable: answered as before, bytes as they are
        assert r.read() == b"{broken"


def test_words_endpoint_lists_marks_newest_first(server):
    assert get("/api/words") == (200, {"words": []})
    for h in ("a", "b"):
        post("/api/words/vote", {"head": h, "vote": "up"}, origin=EXT)
    s, r = get("/api/words")
    assert s == 200 and {w["head"] for w in r["words"]} == {"a", "b"}
    assert get("/api/words", origin="https://www.netflix.com")[0] == 403
    assert get("/api/words", host="evil.example")[0] == 403


def test_a_prime_title_is_opened_and_synced(server, tmp_path):
    from test_subtitles import PRIME
    vid = "amzn1.dv.gti.0e966bc5-aa69-4ee8-a6e1-ee97f3c1dc5c"
    s, r = post("/api/stream/open", {"site": "pv", "id": vid, "title": "T", "en": PRIME, "zh": None}, origin=EXT)
    assert s == 200 and len(r["cues"]) == 1
    assert (tmp_path / f"pv-{vid}").is_dir()
    s, r = post("/api/stream/sync", {"site": "pv", "id": vid, "start": 0, "end": 1, "since": 0}, origin=EXT)
    assert s == 200 and r["error"] is None and r["lines"] == []   # the first sync asks for the lines ...
    s, r = post("/api/stream/sync", {"site": "pv", "id": vid, "start": 0, "end": 1, "since": 0}, origin=EXT)
    assert [l["zh"] for l in r["lines"]] == ["译0"]               # ... the second collects them
