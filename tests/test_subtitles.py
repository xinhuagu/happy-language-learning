import pytest

import subtitles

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
    raw = subtitles.parse_ttml(TTML)
    assert [c["s"] for c in raw] == [1.0, 3.0, 6.5, 9.0]
    assert raw[1] == {"s": 3.0, "e": 5.0, "text": "Tom & I can't call it off now."}


@pytest.mark.parametrize("bad", ["not xml", "<html></html>", '<!DOCTYPE tt [<!ENTITY a "b">]><tt/>'])
def test_parse_ttml_rejects(bad):
    with pytest.raises(ValueError):
        subtitles.parse_ttml(bad)


def test_fallback_zh_takes_the_longest_overlap():
    en = [{"s": 3.0, "e": 5.0}, {"s": 6.5, "e": 8.0}, {"s": 20.0, "e": 21.0}]
    zh = [{"s": 2.0, "e": 3.2, "text": "前"}, {"s": 3.1, "e": 5.0, "text": "中"}, {"s": 6.0, "e": 9.0, "text": "后"}]
    assert subtitles.fallback_zh(en, zh) == ["中", "后", ""]


# the same kind of file as Prime Video serves it: clock times, styled spans, a speaker tag
PRIME = '''<?xml version="1.0" encoding="utf-8"?>
<tt xmlns="http://www.w3.org/ns/ttml" xmlns:tts="http://www.w3.org/ns/ttml#styling" ttp:version="2"
    xmlns:ttm="http://www.w3.org/ns/ttml#metadata" xmlns:ttp="http://www.w3.org/ns/ttml#parameter" xml:lang="en-US">
<head><styling><style xml:id="s0" tts:fontStyle="italic"></style></styling></head><body><div>
<p begin="00:00:02.128" end="00:00:04.130" region="r0">[grand atmospheric music builds]</p>
<p begin="00:01:13.115" end="00:01:16.786" region="r0">[salesman] <span style="s0">The president of our company,</span><br /><span style="s0">Mr. Tyrell, has authorized us</span></p>
</div></body></tt>'''

PRIME_ZH = '''<?xml version="1.0" encoding="utf-8"?>
<tt xmlns="http://www.w3.org/ns/ttml" xmlns:tts="http://www.w3.org/ns/ttml#styling" ttp:version="2"
    xmlns:ttm="http://www.w3.org/ns/ttml#metadata" xmlns:ttp="http://www.w3.org/ns/ttml#parameter" xml:lang="cmn-Hans">
<body><div>
<p begin="00:01:13.115" end="00:01:16.786" region="r0">我们公司的总裁泰瑞尔先生<br />已经放话批准了</p>
</div></body></tt>'''


def test_parse_ttml_reads_clock_times_spans_and_breaks():
    # the clock times rounded to two decimals
    assert subtitles.parse_ttml(PRIME) == [
        {"s": 2.13, "e": 4.13, "text": "[grand atmospheric music builds]"},
        {"s": 73.11, "e": 76.79,
         "text": "[salesman] The president of our company, Mr. Tyrell, has authorized us"}]


def test_prime_chinese_line_and_its_fallback_pairing():
    zh = subtitles.parse_ttml(PRIME_ZH)
    assert zh == [{"s": 73.11, "e": 76.79, "text": "我们公司的总裁泰瑞尔先生 已经放话批准了"}]
    en = subtitles.parse_ttml(PRIME)
    assert subtitles.fallback_zh(en, zh) == ["", "我们公司的总裁泰瑞尔先生 已经放话批准了"]


# Captions made for television come with every row on screen as a <p> of its own, placed by a region;
# the rows of one caption share its times and are not in reading order in the file.
ROWS = '''<?xml version="1.0" encoding="utf-8"?>
<tt xmlns="http://www.w3.org/ns/ttml" xmlns:tts="http://www.w3.org/ns/ttml#styling"
    xmlns:ttp="http://www.w3.org/ns/ttml#parameter" ttp:tickRate="10000000" xml:lang="en">
<head><layout>
<region xml:id="low" tts:origin="20.00% 84.67%" tts:extent="60.00% 5.33%"/>
<region xml:id="high" tts:origin="30.00% 79.33%" tts:extent="40.00% 5.33%"/>
<region xml:id="top" tts:displayAlign="after" tts:origin="10.00% 10.00%" tts:extent="80.00% 60.00%"/>
</layout></head><body><div>
<p begin="10000000t" end="30000000t" region="low">to the master for guidance?</p>
<p begin="10000000t" end="30000000t" region="high">So you've come</p>
<p begin="40000000t" end="50000000t" region="high">Yes, hello.</p>
<p begin="60000000t" end="70000000t" tts:origin="10% 85%">third</p>
<p begin="60000000t" end="70000000t" region="top">first</p>
<p begin="60000000t" end="70000000t" region="high">second</p>
<p begin="60000000t" end="80000000t" region="high">longer</p>
</div></body></tt>'''


def test_rows_of_one_caption_are_one_line_read_from_the_top():
    assert subtitles.parse_ttml(ROWS) == [
        {"s": 1.0, "e": 3.0, "text": "So you've come to the master for guidance?"},
        {"s": 4.0, "e": 5.0, "text": "Yes, hello."},
        {"s": 6.0, "e": 7.0, "text": "first second third"},
        {"s": 6.0, "e": 8.0, "text": "longer"}]   # other times: a caption of its own


def test_rows_without_a_place_stay_in_the_order_of_the_file():
    xml = ('<tt xmlns="http://www.w3.org/ns/ttml"><body><div><p begin="1s" end="2s" region="gone">one</p>'
           '<p begin="1s" end="2s">two</p></div></body></tt>')
    assert subtitles.parse_ttml(xml) == [{"s": 1.0, "e": 2.0, "text": "one two"}]


# a made-up talk: 120 different words, two a second
TALK = [f"w{i}" for i in range(120)]


def spoken(late=0.0, per=4):
    """The talk as lines of `per` words, each starting when its first word is said, `late` seconds late."""
    return [{"s": i * 0.5 + late, "e": (i + per) * 0.5 + late, "text": " ".join(TALK[i:i + per])} for i in range(0, len(TALK), per)]


def test_lag_is_how_late_the_written_lines_come_after_the_speech():
    # written lines cut differently from the recognised speech (5 words against 4, with punctuation), 6.5 s late
    written = [dict(c, text=c["text"].title() + ",") for c in spoken(6.5, per=5)]
    assert abs(subtitles.lag(written, spoken()) - 6.5) < 0.3
    assert abs(subtitles.lag(spoken(-3.0, per=6), spoken()) + 3.0) < 0.3


def test_lag_is_nothing_when_small_or_not_to_be_told():
    assert subtitles.lag(spoken(0.2, per=5), spoken()) == 0.0
    other = [{"s": i * 2.0, "e": i * 2.0 + 2, "text": f"x{i} y{i} z{i} q{i}"} for i in range(30)]
    assert subtitles.lag(other, spoken()) == 0.0       # other words altogether
    assert subtitles.lag(spoken(6.5)[:3], spoken()) == 0.0   # three lines say too little
    assert subtitles.lag([], spoken()) == 0.0 and subtitles.lag(spoken(6.5), []) == 0.0
    # lines late by different amounts: no one answer
    drift = [dict(c, s=c["s"] + i * 0.4, e=c["e"] + i * 0.4) for i, c in enumerate(spoken(per=5))]
    assert subtitles.lag(drift, spoken()) == 0.0


def test_moved_takes_the_lag_out_of_every_line():
    assert subtitles.moved([{"s": 7.0, "e": 10.0, "text": "a"}, {"s": 1.0, "e": 2.5, "text": "b"}], 2.0) == [
        {"s": 5.0, "e": 8.0, "text": "a"}, {"s": 0.0, "e": 0.5, "text": "b"}]
