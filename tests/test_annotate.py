import pytest

import annotate

CUES = [{"s": i, "e": i + 1, "words": f"line number {i}".split()} for i in range(10)]


def test_locate_ignores_case_and_punctuation():
    assert annotate.locate(["Call", "it", "off,", "now"], "call it off") == (0, 2)
    assert annotate.locate(["hello"], "bye") is None


def test_build_prompt():
    p = annotate.build_prompt("T", CUES, 5, 2, reference="REF", note=annotate.OFFICIAL_NOTE)
    assert "视频：《T》" in p and "（官方字幕）" in p
    assert "[5] line number 5\n[6] line number 6" in p and "[7]" not in p
    assert "line number 2\nline number 3\nline number 4" in p      # three lines of context
    assert p.rstrip().endswith("REF")
    assert "语音识别所得" in annotate.build_prompt("T", CUES, 0, 1)   # default note; no context at line 0
    assert "前文" not in annotate.build_prompt("T", CUES, 0, 1)


def test_annotate_lines_keeps_the_most_complete_reply(monkeypatch):
    replies = iter([{"cues": [{"i": 5, "zh": "a", "items": []}]},
                    {"cues": [{"i": 5, "zh": "a", "items": []}, {"i": 6, "zh": "b", "items": []}, {"i": 99, "zh": "x"}]}])
    monkeypatch.setattr(annotate, "call_claude", lambda prompt, model: next(replies))
    assert sorted(annotate.annotate_lines(CUES, 5, 2, "T", "sonnet")) == [5, 6]


def test_annotate_lines_declined_twice_raises(monkeypatch):
    calls = []

    def decline(prompt, model):
        calls.append(1)
        raise annotate.Declined("no")

    monkeypatch.setattr(annotate, "call_claude", decline)
    with pytest.raises(annotate.Declined):
        annotate.annotate_lines(CUES, 0, 2, "T", "sonnet")
    assert len(calls) == 2


def test_hel_still_exposes_its_pipeline():
    import hel
    assert callable(hel.annotate_chunk) and callable(hel.assemble) and hel.locate is annotate.locate
