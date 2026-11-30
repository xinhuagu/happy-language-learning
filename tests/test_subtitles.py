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
    # times are the clock values rounded to 2 decimals (73.115 is 73.11 as a float)
    assert subtitles.parse_ttml(PRIME) == [
        {"s": round(2.128, 2), "e": 4.13, "text": "[grand atmospheric music builds]"},
        {"s": round(73.115, 2), "e": round(76.786, 2),
         "text": "[salesman] The president of our company, Mr. Tyrell, has authorized us"}]


def test_prime_chinese_line_and_its_fallback_pairing():
    zh = subtitles.parse_ttml(PRIME_ZH)
    assert zh == [{"s": round(73.115, 2), "e": round(76.786, 2), "text": "我们公司的总裁泰瑞尔先生 已经放话批准了"}]
    en = subtitles.parse_ttml(PRIME)
    assert subtitles.fallback_zh(en, zh) == ["", "我们公司的总裁泰瑞尔先生 已经放话批准了"]
