"""Netflix mode: subtitles read from the Netflix player by the browser extension are translated and
annotated here, line by line, while the episode plays. The video itself never leaves Netflix.
"""
import bisect
import functools
import hashlib
import json
import os
import re
import threading
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import annotate
from annotate import OFFICIAL_NOTE, Declined, locate


# ---------------------------------------------------------------- subtitle files (TTML)

def _local(tag):
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _seconds(value, tick_rate):
    if value.endswith("t"):
        return int(value[:-1]) / tick_rate
    sec = 0.0
    for part in value.rstrip("s").split(":"):
        sec = sec * 60 + float(part)
    return sec


def _text(el):
    """All text inside a <p>; a <br/> is a space, other tags (spans for italics, positioning) vanish."""
    out = [el.text or ""]
    for child in el:
        out.append(" " if _local(child.tag) == "br" else _text(child))
        out.append(child.tail or "")
    return "".join(out)


def parse_ttml(xml):
    """Subtitle lines of a Netflix TTML file: [{"s": seconds, "e": seconds, "text": str}], in time order."""
    if not isinstance(xml, str) or re.search(r"<!(DOCTYPE|ENTITY)", xml, re.I):
        raise ValueError("not a subtitle file")  # a subtitle file declares no entities; refuse rather than expand them
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as e:
        raise ValueError(f"not a subtitle file: {e}") from None
    if _local(root.tag) != "tt":
        raise ValueError("not a subtitle file")
    rate = next((float(v) for k, v in root.attrib.items() if _local(k) == "tickRate"), 10_000_000.0)
    cues = []
    for p in root.iter():
        if _local(p.tag) != "p":
            continue
        try:
            s, e = _seconds(p.attrib["begin"], rate), _seconds(p.attrib["end"], rate)
        except (KeyError, ValueError):
            continue
        text = " ".join(_text(p).split())
        if text:
            cues.append({"s": round(s, 2), "e": round(e, 2), "text": text})
    return sorted(cues, key=lambda c: c["s"])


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


def fallback_zh(en, zh):
    """For each English line, the Chinese line on screen for most of the same time ("" when none is):
    what is shown until the line has its own translation."""
    zh = sorted(zh, key=lambda z: z["s"])
    starts = [z["s"] for z in zh]
    out = []
    for c in en:
        best, text = 0.0, ""
        # only lines that start before this one ends, and not so long before that they must be over
        # (no subtitle line stays up for half a minute); a film has well over a thousand of each
        for z in zh[bisect.bisect_left(starts, c["s"] - 30):bisect.bisect_left(starts, c["e"])]:
            overlap = min(c["e"], z["e"]) - max(c["s"], z["s"])
            if overlap > best:
                best, text = overlap, z["text"]
        out.append(text)
    return out


# ---------------------------------------------------------------- one episode at a time, line by line

FIRST_BATCH = 12   # lines in the batch at the playhead: small, so the first highlights come quickly
BATCH = 30         # lines per request after that
WORKERS = 3        # requests to Claude at the same time, over all episodes
MAX_RANGE = 400    # most lines one sync may ask for, whatever the page sends
BACKOFF = (30, 60, 120, 300, 600)  # seconds to wait after 1, 2, 3... failures in a row

ZH_REFERENCE = """
参考译文（Netflix 官方中文字幕在同一时间段的内容；它的断句和上面的英文行不是一一对应的）：
{ref}

请用它确定人名和专有名词的译法、称谓、语气和语境。译文仍然要逐行对应上面的英文行，不要照搬参考译文的断句。
"""


def _write(path, obj):
    """Replace the file in one step, so a crash never leaves half of it."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False), "utf-8")
    os.replace(tmp, path)


class _Episode:
    def __init__(self, title, sha, cues, zh, lines=None):
        self.title, self.sha, self.cues, self.zh = title, sha, cues, zh
        self.lines = {}     # line number -> record, for every line that has been dealt with
        self.stamp = {}     # line number -> its place in the order lines were finished
        self.seq = 0
        self.busy = set()   # lines in a request that is running
        self.want = None    # (start, end) the page asked for last
        self.touched = 0
        for i in sorted(lines or {}):
            self.finish(lines[i])

    def finish(self, record):
        self.seq += 1
        self.lines[record["i"]] = record
        self.stamp[record["i"]] = self.seq

    def next_batch(self):
        """(start, count) of the next lines to send, or None when the wanted range needs nothing."""
        if not self.want:
            return None
        start, end = self.want
        free = lambda i: i not in self.lines and i not in self.busy
        first = next((i for i in range(start, end) if free(i)), None)
        if first is None:
            return None
        size, count = (FIRST_BATCH if first == start else BATCH), 0
        while count < size and first + count < end and free(first + count):
            count += 1
        return first, count


class Store:
    """Subtitle lines and their annotations for the episodes being watched, kept in
    data_dir/nf-<Netflix video id>/. The page says which lines it wants (those ahead of the playhead);
    only those are sent to Claude, and a line that has been dealt with is never sent again."""

    def __init__(self, data_dir, annotate=annotate.annotate_lines, model="sonnet", workers=WORKERS,
                 run=None, clock=time.monotonic):
        self.dir, self.annotate, self.model, self.workers, self.clock = Path(data_dir), annotate, model, workers, clock
        self.run = run or ThreadPoolExecutor(workers).submit
        self.lock = threading.Lock()
        self.episodes = {}
        self.in_flight = 0
        self.failures = 0     # requests that failed in a row (not refusals: those are answers)
        self.retry_at = 0.0
        self.ticks = 0

    def _load(self, vid):
        """The episode from memory or disk; None when it was never opened."""
        if vid not in self.episodes:
            folder = self.dir / f"nf-{vid}"
            try:
                d = json.loads((folder / "cues.json").read_text("utf-8"))
            except (OSError, ValueError):
                return None
            try:
                lines = {int(i): r for i, r in json.loads((folder / "lines.json").read_text("utf-8")).items()}
            except (OSError, ValueError):
                lines = {}
            # lines saved with a note like "（此行未翻译）" in place of a translation are asked again
            lines = {i: r for i, r in lines.items() if not annotate.is_placeholder(r.get("zh"))}
            self.episodes[vid] = _Episode(d["title"], d["sha"], d["cues"], d["zh"], lines)
        return self.episodes[vid]

    def open(self, vid, title, en_ttml, zh_ttml):
        cues = english_cues(parse_ttml(en_ttml))
        if not cues:
            raise ValueError("no english")
        try:
            zh = parse_ttml(zh_ttml) if zh_ttml else []
        except ValueError:
            zh = []  # the Chinese is only a stopgap and a reference; go on without it
        sha = hashlib.sha1(en_ttml.encode()).hexdigest()
        with self.lock:
            ep = self._load(vid)
            if not ep or ep.sha != sha:
                # first time, or Netflix changed the English subtitles: line numbers would no longer match
                for c, nz in zip(cues, fallback_zh(cues, zh)):
                    c["nz"] = nz
                ep = self.episodes[vid] = _Episode(title, sha, cues, zh)
                folder = self.dir / f"nf-{vid}"
                folder.mkdir(parents=True, exist_ok=True)
                (folder / "lines.json").unlink(missing_ok=True)
                _write(folder / "cues.json", {"title": title, "sha": sha, "cues": cues, "zh": zh})
            elif title and title != ep.title:
                # the name could not be read when the episode was first opened, or Netflix renamed it
                ep.title = title
                _write(self.dir / f"nf-{vid}" / "cues.json", {"title": title, "sha": sha, "cues": ep.cues, "zh": ep.zh})
            return {"cues": ep.cues, "lines": [ep.lines[i] for i in sorted(ep.lines)], "seq": ep.seq}

    def sync(self, vid, start, end, since):
        with self.lock:
            ep = self._load(vid)
            if not ep:
                return None
            start = max(0, start)
            # replacing the range is what drops requests queued for a stretch the viewer has left
            ep.want = (start, min(end, len(ep.cues), start + MAX_RANGE))
            self.ticks += 1
            ep.touched = self.ticks
            jobs = self._pick()
            newer = sorted(i for i, n in ep.stamp.items() if n > since or since > ep.seq)
            reply = {"seq": ep.seq, "lines": [ep.lines[i] for i in newer],
                     "error": "claude" if self.failures >= 2 else None}
        for job in jobs:
            self.run(job)
        return reply

    def _pick(self):
        """Requests to start now (lock held): the most recently asked-about episode first."""
        jobs = []
        if self.clock() < self.retry_at:
            return jobs
        for ep in sorted(self.episodes.values(), key=lambda e: -e.touched):
            while self.in_flight < self.workers and (batch := ep.next_batch()):
                start, count = batch
                ep.busy.update(range(start, start + count))
                self.in_flight += 1
                jobs.append(functools.partial(self._work, ep, start, count))
        return jobs

    def _reference(self, ep, start, count):
        t0, t1 = ep.cues[start]["s"] - 2, ep.cues[start + count - 1]["e"] + 2
        said = "\n".join(z["text"] for z in ep.zh if t0 <= z["s"] <= t1)
        return ZH_REFERENCE.format(ref=said) if said else ""

    def _work(self, ep, start, count):
        try:
            got = self.annotate(ep.cues, start, count, ep.title, self.model,
                                reference=self._reference(ep, start, count), note=OFFICIAL_NOTE)
            ok = True
        except Declined:
            # Claude would not work on this passage. That is its answer: the lines stay without
            # annotation and are not asked about again.
            got, ok = {}, True
        except (Exception, SystemExit):  # usage limit, not logged in, timeout, `claude` missing (sys.exit)
            got, ok = {}, False
        with self.lock:
            self.in_flight -= 1
            ep.busy.difference_update(range(start, start + count))
            vid = next((v for v, e in self.episodes.items() if e is ep), None)  # None: reset while this ran
            if ok and vid:
                for i in range(start, start + count):
                    ep.finish(self._record(ep.cues[i], i, got.get(i) or {}))
                _write(self.dir / f"nf-{vid}" / "lines.json", {str(i): r for i, r in ep.lines.items()})
            if ok:
                self.failures = 0
            elif self.clock() >= self.retry_at:  # requests already running when the wait began don't add to it
                self.failures += 1
                self.retry_at = self.clock() + BACKOFF[min(self.failures, len(BACKOFF)) - 1]
            jobs = self._pick()
        for job in jobs:
            self.run(job)

    @staticmethod
    def _record(cue, i, ann):
        items = []
        for it in ann.get("items") or []:
            if not isinstance(it, dict):
                continue
            span, head = locate(cue["words"], str(it.get("text") or "")), str(it.get("head") or "").strip()
            if span and head:
                items.append({"a": span[0], "b": span[1], "head": head, "pos": str(it.get("pos") or ""),
                              "ipa": str(it.get("ipa") or ""), "zh": str(it.get("zh") or "")})
        return {"i": i, "zh": str(ann.get("zh") or ""), "items": sorted(items, key=lambda x: x["a"])}


# ---------------------------------------------------------------- what the viewer says about the words picked

class Feedback:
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
            return {key: w["vote"] for key, w in self.words.items() if isinstance(w, dict) and w.get("vote") in ("up", "down")}

    def set(self, head, vote, pos="", zh="", source=""):
        """Record `vote` ("up", "down", or None to take a mark back) for the word `head`."""
        if not isinstance(head, str) or not head.strip() or len(head) > 80 or vote not in ("up", "down", None):
            raise ValueError("bad vote")
        key = head.strip().lower()  # the same key the word list groups entries by
        with self.lock:
            if vote is None:
                self.words.pop(key, None)
            else:
                self.words[key] = {"head": head.strip(), "vote": vote, "pos": str(pos or ""), "zh": str(zh or ""),
                                   "source": str(source or ""), "at": int(self.clock())}
            self.path.parent.mkdir(parents=True, exist_ok=True)
            _write(self.path, self.words)
