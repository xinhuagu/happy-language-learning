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


# build_prompt("T", CUES, 5, 2) with no marks, pasted
TODAY = """视频：《T》。下面是按时间顺序的英文字幕行（语音识别所得，个别词可能识别有误，请按上下文理解）。

任务：
1. 把每一行翻译成自然、口语化的简体中文字幕（zh）。一句话被拆成多行时，各行译文要能连起来读。
2. 为一位英语水平较高（约 C1）的学习者，从每行中挑出值得学的词或词组（items），每行 0–3 个：
   高阶词汇（C1/C2）、不常见的短语动词、习语、固定搭配、俚语、地道而不直白的口语表达。
   不要选 B2 及以下的常见词和日常口语（如 perform, ridiculous, priority, by the way, calm down, look forward to, find out），
   不要选人名、地名、品牌名。宁缺毋滥：一行里没有够难的就不选；但不要漏掉少见的习语和地道说法。

每个 item 的字段：
- text：该行中的原文片段，必须与行内文字逐字一致（连续的词，保持原有词形）
  词组跨到下一行时（如这一行以 not too 结尾、下一行以 shabby 开头）不要漏掉：两行各写一个 item，text 是各自行内的那一部分（not too / shabby），
  其余字段两行相同，head 是完整的词组（not too shabby）
- head：词典原形（动词原形、名词单数；词组用通用形式，如 "in one's possession"）
- pos：n. / v. / adj. / adv. / phr. v. / idiom / phr. 等
- ipa：head 的美式音标，如 /ˈprɑːsɪkjuːt/
- zh：在此语境下的简明中文释义（不超过 12 个字）

只输出 JSON，不要任何其他文字，不要代码块标记。必须包含下面“字幕行”中的每一个行号：
{"cues":[{"i":行号,"zh":"译文","items":[{"text":"","head":"","pos":"","ipa":"","zh":""}]}]}

前文（仅供理解上下文，不要输出）：
line number 2
line number 3
line number 4

字幕行：
[5] line number 5
[6] line number 6
"""


def test_prompt_without_level_is_unchanged():
    assert annotate.build_prompt("T", CUES, 5, 2) == TODAY
    assert annotate.build_prompt("T", CUES, 5, 2, level="") == TODAY


def test_level_block_sits_above_the_lines():
    p = annotate.build_prompt("T", CUES, 5, 2, level="LEVEL\n")
    assert p.index("前文") < p.index("LEVEL") < p.index("字幕行：")
    assert p.replace("\nLEVEL\n", "") == TODAY
    assert "LEVEL" in annotate.build_prompt("T", CUES, 0, 1, level="LEVEL\n")  # no context block at line 0


def test_annotate_lines_sends_the_level(monkeypatch):
    sent = []
    reply = {"cues": [{"i": 5, "zh": "a", "items": []}, {"i": 6, "zh": "b", "items": []}]}
    monkeypatch.setattr(annotate, "call_claude", lambda prompt, model: sent.append(prompt) or reply)
    annotate.annotate_lines(CUES, 5, 2, "T", "sonnet", level="LEVEL\n")
    assert "LEVEL" in sent[0]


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


def test_locate_across_finds_a_phrase_that_runs_over_the_line_end():
    assert annotate.locate_across(["either", "way", "not", "too"], ["shabby.", "I'm", "at"], "not too shabby") == (2, 0)
    assert annotate.locate_across(["not", "too"], ["shabby"], "not too") is None      # all of it in the first line
    assert annotate.locate_across(["not", "too"], ["shabby", "at"], "shabby at") is None   # all of it in the second
    assert annotate.locate_across(["not", "too"], ["shabby"], "happy camper") is None


def test_the_prompt_says_how_to_give_a_phrase_that_runs_into_the_next_line():
    assert "跨到下一行" in annotate.build_prompt("T", CUES, 0, 1)
