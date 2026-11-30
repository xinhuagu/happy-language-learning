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


def test_placeholder_is_a_note_in_brackets_not_a_translation():
    for zh in ("（此行未翻译）", "（本段未翻译）", "(未翻译)", "【无法翻译】", " （此行未能翻译。） "):
        assert annotate.is_placeholder(zh), zh
    for zh in ("", "我没法翻译这个", "他说（这句没翻译好）再来一遍", "（笑）", "嗨，杰西卡"):
        assert not annotate.is_placeholder(zh), zh


def test_annotate_lines_asks_again_when_lines_come_back_as_placeholders(monkeypatch):
    replies = iter([{"cues": [{"i": 5, "zh": "（此行未翻译）", "items": []}, {"i": 6, "zh": "（此行未翻译）", "items": []}], "note": "x"},
                    {"cues": [{"i": 5, "zh": "a", "items": []}, {"i": 6, "zh": "b", "items": []}]}])
    monkeypatch.setattr(annotate, "call_claude", lambda prompt, model: next(replies))
    got = annotate.annotate_lines(CUES, 5, 2, "T", "sonnet")
    assert {i: c["zh"] for i, c in got.items()} == {5: "a", 6: "b"}


def test_annotate_lines_puts_together_the_good_lines_of_several_replies(monkeypatch):
    replies = iter([{"cues": [{"i": 5, "zh": "a", "items": []}, {"i": 6, "zh": "（本段未翻译）", "items": []}]},
                    {"cues": [{"i": 5, "zh": "（本段未翻译）", "items": []}, {"i": 6, "zh": "b", "items": []}]}])
    monkeypatch.setattr(annotate, "call_claude", lambda prompt, model: next(replies))
    got = annotate.annotate_lines(CUES, 5, 2, "T", "sonnet")
    assert {i: c["zh"] for i, c in got.items()} == {5: "a", 6: "b"}


def test_annotate_lines_only_placeholders_every_time_is_declined(monkeypatch):
    calls = []

    def placeholders(prompt, model):
        calls.append(1)
        return {"cues": [{"i": 0, "zh": "（此行未翻译）", "items": []}, {"i": 1, "zh": "（此行未翻译）", "items": []}]}

    monkeypatch.setattr(annotate, "call_claude", placeholders)
    with pytest.raises(annotate.Declined):
        annotate.annotate_lines(CUES, 0, 2, "T", "sonnet")
    assert len(calls) == 3


def test_annotate_lines_asks_again_when_a_line_has_no_translation(monkeypatch):
    # two lines shown together translated into the first one, the second left empty
    replies = iter([{"cues": [{"i": 5, "zh": "- a\n- b", "items": []}, {"i": 6, "zh": "", "items": []}]},
                    {"cues": [{"i": 5, "zh": "- a", "items": []}, {"i": 6, "zh": "- b", "items": []}]}])
    monkeypatch.setattr(annotate, "call_claude", lambda prompt, model: next(replies))
    got = annotate.annotate_lines(CUES, 5, 2, "T", "sonnet")
    assert {i: c["zh"] for i, c in got.items()} == {5: "- a", 6: "- b"}   # the reply that is whole wins over the pieces


def test_words_are_picked_for_an_advanced_learner():
    p = annotate.build_prompt("T", CUES, 0, 1)
    assert "约 C1" in p and "C1/C2" in p and "B2 水平" not in p
    assert "不要选 B2 及以下的常见词和日常口语" in p
