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
