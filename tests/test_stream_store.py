import json

import pytest

import annotate
import stream


def ttml(n, word="alpha"):
    """n made-up English lines, two seconds apart."""
    ps = "".join(f'<p begin="{i * 2}0000000t" end="{i * 2 + 1}0000000t">w{i} {word} beta</p>' for i in range(n))
    return f'<tt xmlns="http://www.w3.org/ns/ttml" xml:lang="en"><body><div>{ps}</div></body></tt>'


def make(tmp_path, fn=None, workers=3, now=None):
    """A Store whose batches the test runs by hand (`jobs`) and whose Claude is `fn`, or a stand-in
    that translates every line and picks its first word plus one phrase that is not in the line."""
    calls, jobs = [], []

    def fake(cues, start, count, title, model, reference="", note="", level=""):
        calls.append((start, count))
        if fn:
            return fn(cues, start, count, reference)
        return {i: {"i": i, "zh": f"译{i}",
                    "items": [{"text": cues[i]["words"][0], "head": f"h{i}", "pos": "n.", "ipa": "/x/", "zh": "义"},
                              {"text": "not in line", "head": "x"}]} for i in range(start, start + count)}

    st = stream.Store(tmp_path, annotate=fake, workers=workers, run=jobs.append, clock=now or (lambda: 0.0))
    return st, calls, jobs


def drain(jobs):
    while jobs:
        jobs.pop(0)()


def test_open_returns_cues_and_persists(tmp_path):
    st, _, _ = make(tmp_path)
    r = st.open("nf", "123", "T", ttml(40), None)
    assert len(r["cues"]) == 40 and r["lines"] == [] and r["seq"] == 0
    assert set(r["cues"][0]) == {"s", "e", "words", "wt", "nz"} and (tmp_path / "nf-123" / "cues.json").is_file()


def test_first_batch_is_small_then_thirty(tmp_path):
    st, calls, jobs = make(tmp_path)
    st.open("nf", "123", "T", ttml(100), None)
    st.sync("nf", "123", 0, 100, 0)
    assert len(jobs) == 3
    drain(jobs)
    assert calls == [(0, 12), (12, 30), (42, 30), (72, 28)]


def test_items_are_located_and_unlocatable_dropped(tmp_path):
    st, _, jobs = make(tmp_path)
    st.open("nf", "123", "T", ttml(5), None)
    st.sync("nf", "123", 0, 5, 0)
    drain(jobs)
    line = st.sync("nf", "123", 0, 5, 0)["lines"][0]
    assert line == {"i": 0, "zh": "译0", "items": [{"a": 0, "b": 0, "head": "h0", "pos": "n.", "ipa": "/x/", "zh": "义"}]}


def test_done_lines_are_never_asked_again(tmp_path):                      # spec acceptance 5
    st, calls, jobs = make(tmp_path)
    st.open("nf", "123", "T", ttml(100), None)
    st.sync("nf", "123", 0, 100, 0)
    drain(jobs)
    st.sync("nf", "123", 0, 100, 0)
    assert jobs == []
    st2, calls2, jobs2 = make(tmp_path)
    assert len(st2.open("nf", "123", "T", ttml(100), None)["lines"]) == 100
    st2.sync("nf", "123", 0, 100, 0)
    assert jobs2 == [] and calls2 == []


def test_new_range_replaces_queue(tmp_path):
    st, calls, jobs = make(tmp_path, workers=1)
    st.open("nf", "123", "T", ttml(300), None)
    st.sync("nf", "123", 0, 100, 0)
    st.sync("nf", "123", 200, 260, 0)
    drain(jobs)
    assert calls == [(0, 12), (200, 12), (212, 30), (242, 18)]


def test_in_flight_never_exceeds_workers(tmp_path):
    st, _, jobs = make(tmp_path)
    st.open("nf", "123", "T", ttml(300), None)
    for start in (0, 100, 200, 50):
        st.sync("nf", "123", start, start + 90, 0)
    assert len(jobs) == 3


def test_sync_returns_only_newer_lines(tmp_path):
    st, _, jobs = make(tmp_path)
    st.open("nf", "123", "T", ttml(100), None)
    st.sync("nf", "123", 0, 100, 0)
    jobs.pop(0)()
    r = st.sync("nf", "123", 0, 100, 0)
    assert r["seq"] == 12 and len(r["lines"]) == 12 and st.sync("nf", "123", 0, 100, 12)["lines"] == []


def test_since_ahead_of_seq_returns_everything(tmp_path):
    st, _, jobs = make(tmp_path)
    st.open("nf", "123", "T", ttml(20), None)
    st.sync("nf", "123", 0, 20, 0)
    drain(jobs)
    assert len(st.sync("nf", "123", 0, 20, 9999)["lines"]) == 20


def test_loads_from_disk_after_restart(tmp_path):
    st, _, jobs = make(tmp_path)
    st.open("nf", "123", "T", ttml(20), None)
    st.sync("nf", "123", 0, 20, 0)
    drain(jobs)
    st2, _, _ = make(tmp_path)
    assert len(st2.sync("nf", "123", 0, 20, 0)["lines"]) == 20 and st2.sync("nf", "999", 0, 1, 0) is None


def test_different_english_resets(tmp_path):
    st, _, jobs = make(tmp_path)
    st.open("nf", "123", "T", ttml(20), None)
    st.sync("nf", "123", 0, 20, 0)
    drain(jobs)
    assert st.open("nf", "123", "T", ttml(20, word="gamma"), None)["lines"] == []


def test_declined_lines_are_done_and_empty(tmp_path):
    def decline(*a):
        raise annotate.Declined("no")

    st, calls, jobs = make(tmp_path, fn=decline)
    st.open("nf", "123", "T", ttml(12), None)
    st.sync("nf", "123", 0, 12, 0)
    drain(jobs)
    r = st.sync("nf", "123", 0, 12, 0)
    assert [line["zh"] for line in r["lines"]] == [""] * 12 and r["error"] is None and jobs == [] and len(calls) == 1


def test_failures_back_off_then_recover(tmp_path):
    t, fail = [0.0], [True]

    def flaky(cues, start, count, ref):
        if fail[0]:
            raise RuntimeError("usage limit")
        return {i: {"i": i, "zh": "好", "items": []} for i in range(start, start + count)}

    st, calls, jobs = make(tmp_path, fn=flaky, workers=1, now=lambda: t[0])
    st.open("nf", "123", "T", ttml(12), None)
    st.sync("nf", "123", 0, 12, 0)
    drain(jobs)
    assert st.sync("nf", "123", 0, 12, 0)["error"] is None and jobs == []       # one failure: quiet, waiting 30 s
    t[0] = 31
    st.sync("nf", "123", 0, 12, 0)
    drain(jobs)
    assert st.sync("nf", "123", 0, 12, 0)["error"] == "claude" and jobs == []   # two in a row: say so, wait 60 s
    t[0] = 92
    fail[0] = False
    st.sync("nf", "123", 0, 12, 0)
    drain(jobs)
    r = st.sync("nf", "123", 0, 12, 0)
    assert r["error"] is None and len(r["lines"]) == 12 and len(calls) == 3


def test_system_exit_counts_as_failure(tmp_path):
    def gone(*a):
        raise SystemExit("claude CLI not found")

    st, _, jobs = make(tmp_path, fn=gone)
    st.open("nf", "123", "T", ttml(12), None)
    st.sync("nf", "123", 0, 12, 0)
    drain(jobs)
    assert st.sync("nf", "123", 0, 12, 0)["lines"] == []


def test_reference_carries_the_chinese_for_the_same_stretch(tmp_path):
    seen = []

    def spy(cues, start, count, ref):
        seen.append(ref)
        return {}

    zh = ('<tt xmlns="http://www.w3.org/ns/ttml" xml:lang="zh-Hans"><body><div><p begin="0t" end="10000000t">你好</p>'
          '<p begin="9000000000t" end="9010000000t">很后面</p></div></body></tt>')
    st, _, jobs = make(tmp_path, fn=spy)
    st.open("nf", "123", "T", ttml(5), zh)
    st.sync("nf", "123", 0, 5, 0)
    drain(jobs)
    assert "你好" in seen[0] and "很后面" not in seen[0] and seen[0].startswith("\n参考译文")


def test_open_without_english_raises(tmp_path):
    st, _, _ = make(tmp_path)
    with pytest.raises(ValueError):
        st.open("nf", "123", "T", '<tt xmlns="http://www.w3.org/ns/ttml"><body><div><p begin="0t" end="1t">[music]</p></div></body></tt>', None)


def test_placeholder_lines_saved_earlier_are_asked_again_after_restart(tmp_path):
    st, _, jobs = make(tmp_path, fn=lambda cues, start, count, ref: {
        i: {"i": i, "zh": "（此行未翻译）" if i in (2, 3) else f"译{i}", "items": []} for i in range(start, start + count)})
    st.open("nf", "123", "T", ttml(5), None)
    st.sync("nf", "123", 0, 5, 0)
    drain(jobs)

    st2, calls, jobs2 = make(tmp_path)
    assert [r["i"] for r in st2.open("nf", "123", "T", ttml(5), None)["lines"]] == [0, 1, 4]
    st2.sync("nf", "123", 0, 5, 0)
    drain(jobs2)
    assert calls == [(2, 2)]
    assert [r["zh"] for r in st2.sync("nf", "123", 0, 5, 0)["lines"]] == ["译0", "译1", "译2", "译3", "译4"]


def test_title_learned_later_is_kept_and_used(tmp_path):
    seen = []
    st = stream.Store(tmp_path, annotate=lambda cues, start, count, title, model, **kw: seen.append(title) or {},
                       run=lambda job: job(), clock=lambda: 0.0)
    st.open("nf", "123", "", ttml(5), None)                 # opened when the title could not be read
    st.open("nf", "123", "瑞克和莫蒂 - 试播集", ttml(5), None)
    st.open("nf", "123", "", ttml(5), None)                 # a later failure to read it does not wipe it
    st.sync("nf", "123", 0, 5, 0)
    assert seen == ["瑞克和莫蒂 - 试播集"]
    st2 = stream.Store(tmp_path, annotate=lambda *a, **kw: {}, run=lambda job: None, clock=lambda: 0.0)
    st2.open("nf", "123", "", ttml(5), None)
    assert st2.episodes[("nf", "123")].title == "瑞克和莫蒂 - 试播集"


def test_a_folder_written_before_sites_existed_is_still_read(tmp_path):
    # written by the old code as data/nf-123
    st, _, jobs = make(tmp_path)
    st.open("nf", "123", "T", ttml(5), None)
    st.sync("nf", "123", 0, 5, 0)
    drain(jobs)
    assert (tmp_path / "nf-123" / "lines.json").is_file()
    st2, calls, jobs2 = make(tmp_path)
    assert len(st2.open("nf", "123", "T", ttml(5), None)["lines"]) == 5
    st2.sync("nf", "123", 0, 5, 0)
    assert jobs2 == [] and calls == []


def test_sites_do_not_share_ids(tmp_path):
    st, _, jobs = make(tmp_path)
    st.open("nf", "123", "N", ttml(5), None)
    st.sync("nf", "123", 0, 5, 0)
    drain(jobs)
    st.open("pv", "123", "P", ttml(7, word="gamma"), None)
    st.sync("pv", "123", 0, 7, 0)
    drain(jobs)
    # the nf video keeps its title and its finished lines
    assert len(st.open("nf", "123", "", ttml(5), None)["lines"]) == 5
    st2, calls, jobs2 = make(tmp_path)
    nf, pv = st2.open("nf", "123", "", ttml(5), None), st2.open("pv", "123", "", ttml(7, word="gamma"), None)
    assert (len(nf["cues"]), len(nf["lines"])) == (5, 5) and (len(pv["cues"]), len(pv["lines"])) == (7, 7)
    for site, title in (("nf", "N"), ("pv", "P")):
        assert json.loads((tmp_path / f"{site}-123" / "cues.json").read_text("utf-8"))["title"] == title
        assert st2.episodes[site, "123"].title == title


def test_reference_names_the_site(tmp_path):
    zh = ('<tt xmlns="http://www.w3.org/ns/ttml" xml:lang="zh-Hans"><body><div><p begin="0t" end="10000000t">你好</p>'
          '</div></body></tt>')
    for site, name in (("nf", "Netflix"), ("pv", "Prime Video")):
        seen = []

        def spy(cues, start, count, ref):
            seen.append(ref)
            return {}

        st, _, jobs = make(tmp_path / site, fn=spy)
        st.open(site, "123", "T", ttml(5), zh)
        st.sync(site, "123", 0, 5, 0)
        drain(jobs)
        assert f"参考译文（{name} 官方中文字幕" in seen[0]


def test_valid_id():
    assert all(stream.valid_id(v) for v in ("123", "0G0P6ZAGVW8MMVO6FNEERP69UK", "a.b_c-d", "x" * 80))
    assert not any(stream.valid_id(v) for v in ("", "..", ".x", "a/b", "a\\b", "x" * 81, "a b", 5, None))


def test_stream_reads_the_hidden_set_at_every_reply(tmp_path):
    hidden = set()
    jobs = []

    def fake(cues, start, count, title, model, reference="", note="", level=""):
        return {i: {"i": i, "zh": "译", "items": [{"text": cues[i]["words"][0], "head": "h0", "pos": "n.", "ipa": "/x/", "zh": "义"}]}
                for i in range(start, start + count)}

    st = stream.Store(tmp_path, annotate=fake, run=jobs.append, hidden=lambda: frozenset(hidden))
    st.open("nf", "123", "T", ttml(3), None)
    st.sync("nf", "123", 0, 3, 0)
    drain(jobs)
    heads = lambda r: [it["head"] for ln in r["lines"] for it in ln["items"]]
    assert heads(st.sync("nf", "123", 0, 3, 0)) == ["h0"] * 3
    hidden.add("h0")
    assert heads(st.sync("nf", "123", 0, 3, 0)) == [] and len(st.sync("nf", "123", 0, 3, 0)["lines"]) == 3
    assert [it["head"] for ln in st.open("nf", "123", "T", ttml(3), None)["lines"] for it in ln["items"]] == []
    saved = json.loads((tmp_path / "nf-123" / "lines.json").read_text("utf-8"))
    assert all(r["items"][0]["head"] == "h0" for r in saved.values())
    hidden.clear()
    assert heads(st.sync("nf", "123", 0, 3, 0)) == ["h0"] * 3


def test_stream_passes_the_level_of_the_moment(tmp_path):
    level, seen, jobs = ["one"], [], []

    def fake(cues, start, count, title, model, reference="", note="", level=""):
        seen.append(level)
        return {i: {"i": i, "zh": "译", "items": []} for i in range(start, start + count)}

    st = stream.Store(tmp_path, annotate=fake, workers=1, run=jobs.append, level=lambda: level[0])
    st.open("nf", "123", "T", ttml(30), None)
    st.sync("nf", "123", 0, 3, 0)
    drain(jobs)
    level[0] = "two"
    st.sync("nf", "123", 20, 23, 0)
    drain(jobs)
    assert seen == ["one", "two"]


def test_lines_kept_from_an_older_reading_of_the_same_file_are_read_again(tmp_path):
    # the same English file, but the folder holds what an earlier version made of it (a caption's rows
    # as lines of their own): the line numbers no longer fit, so it starts over
    st, _, jobs = make(tmp_path)
    fresh = st.open("nf", "123", "T", ttml(5), None)["cues"]
    st.sync("nf", "123", 0, 5, 0)
    drain(jobs)
    path = tmp_path / "nf-123" / "cues.json"
    d = json.loads(path.read_text("utf-8"))
    d["cues"].insert(1, dict(d["cues"][0], words=["old", "row"], wt=[0.0, 0.5]))
    path.write_text(json.dumps(d), "utf-8")
    r = make(tmp_path)[0].open("nf", "123", "T", ttml(5), None)
    assert r["cues"] == fresh and r["lines"] == [] and r["seq"] == 0
    assert not (tmp_path / "nf-123" / "lines.json").exists()
