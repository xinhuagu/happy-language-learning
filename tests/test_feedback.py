import json

import pytest

import netflix


def test_votes_are_kept_by_lowercase_head_and_survive_restart(tmp_path):
    path = tmp_path / "word-feedback.json"
    f = netflix.Feedback(path, clock=lambda: 100.9)
    f.set("Call off", "up", pos="phr. v.", zh="取消", source="nf-1")
    f.set("leverage", "down")
    assert f.votes() == {"call off": "up", "leverage": "down"}
    assert netflix.Feedback(path).votes() == {"call off": "up", "leverage": "down"}
    assert json.loads(path.read_text("utf-8"))["call off"] == {
        "head": "Call off", "vote": "up", "pos": "phr. v.", "zh": "取消", "source": "nf-1", "at": 100}


def test_clearing_a_vote_removes_it(tmp_path):
    f = netflix.Feedback(tmp_path / "word-feedback.json")
    f.set("leverage", "up")
    f.set("Leverage", None)
    assert f.votes() == {}


@pytest.mark.parametrize("head, vote", [("x", "sideways"), ("", "up"), ("   ", "up"), ("x" * 81, "up"), (5, "up")])
def test_bad_votes_are_refused(tmp_path, head, vote):
    with pytest.raises(ValueError):
        netflix.Feedback(tmp_path / "word-feedback.json").set(head, vote)


def test_a_damaged_file_is_not_a_reason_to_fail(tmp_path):
    path = tmp_path / "word-feedback.json"
    path.write_text("{not json", "utf-8")
    assert netflix.Feedback(path).votes() == {}
