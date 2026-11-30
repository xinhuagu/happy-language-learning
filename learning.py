"""What is learned from the words of a subtitle line: how a line is split into words, what makes two
entries the same word, and the viewer's marks on word-list entries.
"""
import json
import os
import re
import threading
import time
from pathlib import Path


def english_cues(raw):
    """Spoken English lines, cleaned the way hel.srt_cues cleans an .srt: [sound descriptions] and music
    notes go, lines left without a letter are dropped. A subtitle line has no per-word timing, so the
    words are spread across it by length."""
    cues = []
    for c in raw:
        words = re.sub(r"\[[^\]]*\]", "", c["text"]).replace("♪", " ").split()
        if not re.search(r"[A-Za-z]", " ".join(words)):
            continue
        s, e = c["s"], c["e"]
        total, acc, wt = sum(len(w) + 1 for w in words), 0, []
        for w in words:
            wt.append(round(s + (e - s) * acc / total, 2))
            acc += len(w) + 1
        cues.append({"s": s, "e": e, "words": words, "wt": wt})
    return cues


def key(head):
    """A word's identity: the head without case or outer space. Marks and the word list both use it."""
    return head.strip().lower()


def visible_items(items, hidden):
    """The items of a stream line without the words the viewer marked too easy."""
    return [it for it in items if key(it["head"]) not in hidden]


def without_hidden(data, hidden):
    """A copy of a local video's data.json without the hidden entries: their items leave the cues and
    the entry numbers (`e`) of the others are renumbered. Everything else, counts and `n` included, stays."""
    entries = data.get("entries", [])
    new, kept = {}, []
    for i, e in enumerate(entries):
        if key(e["head"]) not in hidden:
            new[i] = len(kept)
            kept.append(e)
    cues = [dict(c, items=[dict(it, e=new[it["e"]]) for it in c["items"] if it["e"] in new]) if "items" in c else c
            for c in data.get("cues", [])]
    return dict(data, entries=kept, cues=cues)


def write_json(path, obj):
    """Replace the file in one step, so a crash never leaves half of it."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False), "utf-8")
    os.replace(tmp, path)


def level_note(examples):
    """The words the viewer marked, as a block for the prompt that shows how hard to choose; empty when
    there are no marks. Ends with a newline so it sits on its own lines."""
    lines = [("觉得太简单，不要再选这一类", examples["down"]), ("觉得值得学，选得对", examples["up"])]
    lines = [f"- {what}：{'、'.join(heads)}\n" for what, heads in lines if heads]
    if not lines:
        return ""
    return "学习者对以前选出的词的反馈（据此把握选词难度；地道的短语和习语仍然要选）：\n" + "".join(lines)


class Marks:
    """The viewer's marks on word-list entries, one per word, in a single file: "up" (a word worth
    learning, well picked) or "down" (too easy). Nothing is recorded unless they click. Kept with enough
    around each word (part of speech, meaning, where it was seen) to judge their level from later."""

    def __init__(self, path, clock=time.time):
        self.path, self.clock, self.lock = Path(path), clock, threading.Lock()
        try:
            self.words = json.loads(self.path.read_text("utf-8"))
        except (OSError, ValueError):
            self.words = {}  # no file yet, or one damaged by hand: start empty rather than refuse to run
        if not isinstance(self.words, dict):
            self.words = {}

    def votes(self):
        with self.lock:
            return {k: w["vote"] for k, w in self.words.items() if isinstance(w, dict) and w.get("vote") in ("up", "down")}

    def hidden(self):
        """The keys marked "down"."""
        with self.lock:
            return frozenset(k for k, w in self.words.items() if isinstance(w, dict) and w.get("vote") == "down")

    def listing(self):
        """Every marked word, newest first. A file edited by hand may hold entries that are not usable; they are left out."""
        with self.lock:
            out = []
            for k, w in self.words.items():
                if not isinstance(w, dict) or w.get("vote") not in ("up", "down"):
                    continue
                at = w.get("at")
                out.append({"head": w.get("head") if isinstance(w.get("head"), str) else k, "vote": w["vote"],
                            "pos": str(w.get("pos") or ""), "zh": str(w.get("zh") or ""), "source": str(w.get("source") or ""),
                            "at": at if type(at) in (int, float) else 0})
        return sorted(out, key=lambda w: -w["at"])

    def examples(self, n=40):
        """The heads of the `n` most recently marked words of each kind, newest first, as stored."""
        marked = self.listing()
        return {v: [w["head"] for w in marked if w["vote"] == v][:n] for v in ("up", "down")}

    def set(self, head, vote, pos="", zh="", source=""):
        """Record `vote` ("up", "down", or None to take a mark back) for the word `head`."""
        if not isinstance(head, str) or not head.strip() or len(head) > 80 or vote not in ("up", "down", None):
            raise ValueError("bad vote")
        word = key(head)  # the same key the word list groups entries by
        with self.lock:
            if vote is None:
                self.words.pop(word, None)
            else:
                self.words[word] = {"head": head.strip(), "vote": vote, "pos": str(pos or ""), "zh": str(zh or ""),
                                   "source": str(source or ""), "at": int(self.clock())}
            self.path.parent.mkdir(parents=True, exist_ok=True)
            write_json(self.path, self.words)
