import json

import pytest

import learning
import subtitles
from test_subtitles import TTML


def test_votes_are_kept_by_lowercase_head_and_survive_restart(tmp_path):
    path = tmp_path / "word-feedback.json"
    f = learning.Marks(path, clock=lambda: 100.9)
    f.set("Call off", "up", pos="phr. v.", zh="取消", source="nf-1")
    f.set("leverage", "down")
    assert f.votes() == {"call off": "up", "leverage": "down"}
    assert learning.Marks(path).votes() == {"call off": "up", "leverage": "down"}
    assert json.loads(path.read_text("utf-8"))["call off"] == {
        "head": "Call off", "vote": "up", "pos": "phr. v.", "zh": "取消", "source": "nf-1", "at": 100}


def test_clearing_a_vote_removes_it(tmp_path):
    f = learning.Marks(tmp_path / "word-feedback.json")
    f.set("leverage", "up")
    f.set("Leverage", None)
    assert f.votes() == {}


@pytest.mark.parametrize("head, vote", [("x", "sideways"), ("", "up"), ("   ", "up"), ("x" * 81, "up"), (5, "up")])
def test_bad_votes_are_refused(tmp_path, head, vote):
    with pytest.raises(ValueError):
        learning.Marks(tmp_path / "word-feedback.json").set(head, vote)


def test_a_damaged_file_is_not_a_reason_to_fail(tmp_path):
    path = tmp_path / "word-feedback.json"
    path.write_text("{not json", "utf-8")
    assert learning.Marks(path).votes() == {}


def test_english_cues_drop_descriptions_and_time_words():
    cues = learning.english_cues(subtitles.parse_ttml(TTML))
    assert [c["s"] for c in cues] == [3.0, 6.5, 9.0]
    assert cues[0]["words"] == ["Tom", "&", "I", "can't", "call", "it", "off", "now."]
    assert cues[1]["words"] == ["la", "la"] and cues[2]["words"] == ["-", "Really?", "-", "Yes."]
    wt = cues[0]["wt"]
    assert wt[0] == 3.0 and wt == sorted(wt) and wt[-1] < 5.0 and len(wt) == 8


def test_key_is_the_word_without_case_or_outer_space():
    assert learning.key("  Run Late ") == "run late"


def test_hidden_matches_whatever_the_capitals_and_spaces(tmp_path):
    m = learning.Marks(tmp_path / "w.json")
    m.set("fancy", "down")
    items = [{"a": 0, "b": 0, "head": "Fancy "}, {"a": 1, "b": 1, "head": "kedgeree"}]
    assert learning.visible_items(items, m.hidden()) == [{"a": 1, "b": 1, "head": "kedgeree"}]
    assert len(items) == 2


def test_without_hidden_renumbers_and_keeps_the_rest():
    data = {"title": "T", "entries": [{"head": "a", "count": 1}, {"head": "b", "count": 2}, {"head": "c", "count": 1}],
            "cues": [{"s": 0, "items": [{"a": 0, "b": 0, "e": 1, "n": 0}]},
                     {"s": 1, "items": [{"a": 0, "b": 0, "e": 0, "n": 0}, {"a": 2, "b": 2, "e": 2, "n": 0}, {"a": 4, "b": 4, "e": 1, "n": 1}]}]}
    out = learning.without_hidden(data, frozenset({"b"}))
    assert [e["head"] for e in out["entries"]] == ["a", "c"] and out["entries"][1]["count"] == 1
    assert out["cues"][0]["items"] == [] and [it["e"] for it in out["cues"][1]["items"]] == [0, 1]
    assert [it["n"] for it in out["cues"][1]["items"]] == [0, 0] and out["cues"][1]["s"] == 1
    assert len(data["entries"]) == 3 and out["title"] == "T"
    assert [it["e"] for it in data["cues"][1]["items"]] == [0, 2, 1]


def test_a_damaged_marks_file_hides_nothing_and_lists_nothing(tmp_path):
    path = tmp_path / "w.json"
    path.write_text('{"x": 5, "y": {"vote": "down"}, "z": {"head": "z", "vote": "sideways"}, '
                    '"w": {"vote": "up", "at": "soon"}}', "utf-8")
    m = learning.Marks(path)
    assert m.hidden() == frozenset({"y"})
    assert m.listing() == [{"head": "y", "vote": "down", "pos": "", "zh": "", "source": "", "at": 0},
                           {"head": "w", "vote": "up", "pos": "", "zh": "", "source": "", "at": 0}]
    path.write_text("[1, 2]", "utf-8")
    assert learning.Marks(path).hidden() == frozenset() and learning.Marks(path).listing() == []


def test_listing_is_newest_first(tmp_path):
    t = iter([5, 9, 7])
    m = learning.Marks(tmp_path / "w.json", clock=lambda: next(t))
    for h, v in (("a", "up"), ("b", "down"), ("c", "up")):
        m.set(h, v, "n.", "义", "nf-1")
    assert [w["head"] for w in m.listing()] == ["b", "c", "a"]
    assert m.listing()[0] == {"head": "b", "vote": "down", "pos": "n.", "zh": "义", "source": "nf-1", "at": 9}


def test_examples_are_the_latest_forty_of_each(tmp_path):
    now = [0]
    f = learning.Marks(tmp_path / "word-feedback.json", clock=lambda: now[0])
    for i in range(45):
        now[0] = i + 1
        f.set(f"easy{i}", "down")
    now[0] = 100
    f.set("Call off", "up")
    now[0] = 101
    f.set("leverage", "up")
    ex = f.examples()
    assert ex["down"] == [f"easy{i}" for i in range(44, 4, -1)]   # 40 of 45, newest first
    assert ex["up"] == ["leverage", "Call off"]                    # heads as stored
    assert f.examples(n=2)["down"] == ["easy44", "easy43"]


def test_examples_skip_unusable_entries_of_a_hand_edited_file(tmp_path):
    path = tmp_path / "word-feedback.json"
    path.write_text(json.dumps({"a": {"head": "A", "vote": "up", "at": 5}, "b": "junk", "c": {"vote": "maybe"},
                                "d": {"vote": "down", "at": "x"}}), "utf-8")
    assert learning.Marks(path).examples() == {"up": ["A"], "down": ["d"]}


def test_level_note_is_empty_without_marks():
    assert learning.level_note({"up": [], "down": []}) == ""
    head = "学习者对以前选出的词的反馈（据此把握选词难度；地道的短语和习语仍然要选）：\n"
    down = "- 觉得太简单，不要再选这一类：perform、calm down\n"
    up = "- 觉得值得学，选得对：leverage\n"
    assert learning.level_note({"up": [], "down": ["perform", "calm down"]}) == head + down
    assert learning.level_note({"up": ["leverage"], "down": []}) == head + up
    assert learning.level_note({"up": ["leverage"], "down": ["perform", "calm down"]}) == head + down + up


def test_english_cues_drop_a_speaker_tag_with_the_sound_descriptions():
    from test_subtitles import PRIME
    cues = learning.english_cues(subtitles.parse_ttml(PRIME))
    assert len(cues) == 1                       # the music line is gone, the speaker line stays
    assert cues[0]["words"] == ["The", "president", "of", "our", "company,", "Mr.", "Tyrell,", "has", "authorized", "us"]
    assert (cues[0]["s"], cues[0]["e"]) == (73.11, 76.79)
