import pytest

import netflix

# made-up lines in the shape of a Netflix subtitle file
TTML = '''<?xml version="1.0" encoding="utf-8"?>
<tt xmlns="http://www.w3.org/ns/ttml" xmlns:ttp="http://www.w3.org/ns/ttml#parameter" ttp:tickRate="10000000" xml:lang="en">
<body><div>
<p begin="90000000t" end="100000000t">- Really?  - Yes.</p>
<p begin="10000000t" end="25000000t">[door creaks]</p>
<p begin="30000000t" end="50000000t">Tom &amp; I can't<br/>call it <span>off</span> now.</p>
<p begin="00:00:06.500" end="00:00:08.000">♪ la la ♪</p>
</div></body></tt>'''


def test_parse_ttml():
    raw = netflix.parse_ttml(TTML)
    assert [c["s"] for c in raw] == [1.0, 3.0, 6.5, 9.0]
    assert raw[1] == {"s": 3.0, "e": 5.0, "text": "Tom & I can't call it off now."}


@pytest.mark.parametrize("bad", ["not xml", "<html></html>", '<!DOCTYPE tt [<!ENTITY a "b">]><tt/>'])
def test_parse_ttml_rejects(bad):
    with pytest.raises(ValueError):
        netflix.parse_ttml(bad)


def test_english_cues_drop_descriptions_and_time_words():
    cues = netflix.english_cues(netflix.parse_ttml(TTML))
    assert [c["s"] for c in cues] == [3.0, 6.5, 9.0]
    assert cues[0]["words"] == ["Tom", "&", "I", "can't", "call", "it", "off", "now."]
    assert cues[1]["words"] == ["la", "la"] and cues[2]["words"] == ["-", "Really?", "-", "Yes."]
    wt = cues[0]["wt"]
    assert wt[0] == 3.0 and wt == sorted(wt) and wt[-1] < 5.0 and len(wt) == 8


def test_fallback_zh_takes_the_longest_overlap():
    en = [{"s": 3.0, "e": 5.0}, {"s": 6.5, "e": 8.0}, {"s": 20.0, "e": 21.0}]
    zh = [{"s": 2.0, "e": 3.2, "text": "前"}, {"s": 3.1, "e": 5.0, "text": "中"}, {"s": 6.0, "e": 9.0, "text": "后"}]
    assert netflix.fallback_zh(en, zh) == ["中", "后", ""]
