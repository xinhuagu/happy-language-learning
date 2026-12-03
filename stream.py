"""Streaming mode: subtitles read from a video site's player by the browser extension are translated and
annotated here, line by line, while the video plays. The video itself never leaves the site.
"""
import functools
import hashlib
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import annotate
from learning import english_cues, key, visible_items, write_json
from subtitles import fallback_zh, lag, moved, parse_ttml
from annotate import ASR_NOTE, OFFICIAL_NOTE, Declined, locate, locate_across


SITES = {"nf": "Netflix", "pv": "Prime Video", "yts": "YouTube"}  # site code (the folder prefix) -> name shown to Claude


def valid_id(vid):
    """Whether `vid` can be a folder name here: letters, digits, . _ -, 1-80 characters, no leading dot."""
    return isinstance(vid, str) and re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9._-]{0,79}", vid) is not None


# ---------------------------------------------------------------- one episode at a time, line by line

FIRST_BATCH = 12   # lines in the batch at the playhead: small, so the first highlights come quickly
BATCH = 30         # lines per request after that
WORKERS = 3        # requests to Claude at the same time, over all episodes
MAX_RANGE = 400    # most lines one sync may ask for, whatever the page sends
BACKOFF = (30, 60, 120, 300, 600)  # seconds to wait after 1, 2, 3... failures in a row

ZH_REFERENCE = """
参考译文（{name} 官方中文字幕在同一时间段的内容；它的断句和上面的英文行不是一一对应的）：
{ref}

请用它确定人名和专有名词的译法、称谓、语气和语境。译文仍然要逐行对应上面的英文行，不要照搬参考译文的断句。
"""

CAPITALS = """
这部片子的字幕是全大写字母写的（老式电视字幕的写法）。请在每一个全大写的行的输出里加一个字段 "en"：把该行改成正常
大小写后的整行英文（句子开头、人名、地名、专有名词和 I 大写，其余小写；一句话被拆成多行时，接着上一行说下去的行开头
不大写）。例如 "LOOK, MAN. I TOLD CARL" 的 "en" 是 "Look, man. I told Carl"。不要把大写原样抄回来。
只改大小写：词、标点和词的顺序必须与原行完全一致，不要增删任何内容。
"""

RECOGNISED = """
这些字幕是语音识别出来的，没有标点和大小写。请在每一行的输出里加一个字段 "en"：给该行加上标点和正常大小写后的
整行英文（句子开头、人名、地名、专有名词和 I 大写；一句话被拆成多行时，接着上一行说下去的行开头不大写，没说完的行末尾
不加句号）。例如 "so what i want to talk about today is" 的 "en" 是 "So what I want to talk about today is"。
只加标点、改大小写：词本身、词数和词的顺序必须与原行完全一致，不要改正、增删或合并任何词。
"""


def shouted(words):
    """Whether a line is written all in capitals: nothing in lower case, and a word long enough to tell
    (I, OK and TV are capitals in any line)."""
    text = " ".join(words)
    return text == text.upper() and re.search(r"[A-Z]{3}", text) is not None


def in_capitals(cues):
    """Whether a subtitle file is one written in capitals: more of its lines are than have a lower-case
    letter (sound descriptions can be in lower case in such a file; one shouted line does not make one)."""
    lower = sum(1 for c in cues if re.search(r"[a-z]", " ".join(c["words"])))
    return sum(1 for c in cues if shouted(c["words"])) > lower


def rolled(lines):
    """Recognised speech as lines that follow one another: the site keeps each line up while the next
    one is said under it, so here a line ends where the next begins."""
    lines = sorted(lines, key=lambda c: c["s"])
    return [dict(c, e=min(c["e"], lines[i + 1]["s"]) if i + 1 < len(lines) and lines[i + 1]["s"] > c["s"] else c["e"])
            for i, c in enumerate(lines)]


def bare(cues):
    """Whether recognised speech came without punctuation (older recognition; now it mostly has it, and
    capitals): fewer than one line in ten has any."""
    return 10 * sum(1 for c in cues if re.search(r"[.,?!]", " ".join(c["words"]))) < len(cues)


class _Episode:
    def __init__(self, title, sha, cues, zh, lines=None, auto=False):
        self.title, self.sha, self.cues, self.zh = title, sha, cues, zh
        self.auto = auto    # the English is recognised speech: the words not all right
        self.bare = auto and bare(cues)   # and without punctuation or capitals
        self.lines = {}     # line number -> record, for every line that has been dealt with
        self.stamp = {}     # line number -> its place in the order lines were finished
        self.seq = 0
        self.busy = set()   # lines in a request that is running
        self.want = None    # (start, end) the page asked for last
        self.touched = 0
        self.capitals = in_capitals(cues)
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
    """Subtitle lines and their annotations for the videos being watched, kept in
    data_dir/<site>-<video id>/ (nf-123 for video 123 on Netflix). The page says which lines it wants
    (those ahead of the playhead); only those are sent to Claude, and a line that has been dealt with is
    never sent again."""

    def __init__(self, data_dir, annotate=annotate.annotate_lines, model="sonnet", workers=WORKERS,
                 run=None, clock=time.monotonic, hidden=lambda: frozenset(), level=lambda: ""):
        self.dir, self.annotate, self.model, self.workers, self.clock = Path(data_dir), annotate, model, workers, clock
        self.hidden = hidden  # the words not to hand out, asked again for every reply
        self.level = level  # the prompt block about the learner's level, asked again for every request sent
        self.run = run or ThreadPoolExecutor(workers).submit
        self.lock = threading.Lock()
        self.episodes = {}
        self.in_flight = 0
        self.failures = 0     # requests that failed in a row (not refusals: those are answers)
        self.retry_at = 0.0
        self.ticks = 0

    def _folder(self, site, vid):
        return self.dir / f"{site}-{vid}"

    def _load(self, site, vid):
        """The episode from memory or disk; None when it was never opened."""
        if (site, vid) not in self.episodes:
            folder = self._folder(site, vid)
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
            # so are lines in capitals done before their ordinary case was asked for
            if in_capitals(d["cues"]):
                lines = {i: r for i, r in lines.items()
                         if "en" in r or not (0 <= i < len(d["cues"]) and shouted(d["cues"][i]["words"]))}
            self.episodes[site, vid] = _Episode(d["title"], d["sha"], d["cues"], d["zh"], lines, d.get("auto") is True)
        return self.episodes[site, vid]

    def open(self, site, vid, title, en_ttml, zh_ttml, heard_ttml=None, auto=False):
        """`auto`: the English is the site's recognised speech, there being none that somebody wrote.
        `heard_ttml`: the site's recognised speech for the same video, when it has one. It is timed by
        the sound, so it tells when the written subtitles are timed for another cut of the video."""
        en = parse_ttml(en_ttml)
        try:
            zh = parse_ttml(zh_ttml) if zh_ttml else []
        except ValueError:
            zh = []  # the Chinese is only a stopgap and a reference; go on without it
        try:
            late = lag(en, parse_ttml(heard_ttml)) if heard_ttml else 0.0
        except ValueError:
            late = 0.0
        if late:  # the Chinese of an upload is timed like its English
            en, zh = moved(en, late), moved(zh, late)
        cues = english_cues(rolled(en) if auto else en)
        if not cues:
            raise ValueError("no english")
        sha = hashlib.sha1(en_ttml.encode()).hexdigest()
        with self.lock:
            ep = self._load(site, vid)
            read = lambda cs: [(c["s"], c["e"], c["words"]) for c in cs]
            if not ep or ep.sha != sha or ep.auto != auto or read(ep.cues) != read(cues):
                # first time, or the site changed the English subtitles, or the file is read differently now
                # than when the folder was written: line numbers would no longer match
                for c, nz in zip(cues, fallback_zh(cues, zh)):
                    c["nz"] = nz
                ep = self.episodes[site, vid] = _Episode(title, sha, cues, zh, auto=auto)
                folder = self._folder(site, vid)
                folder.mkdir(parents=True, exist_ok=True)
                (folder / "lines.json").unlink(missing_ok=True)
                write_json(folder / "cues.json", {"title": title, "sha": sha, "cues": cues, "zh": zh, "auto": auto})
            elif title and title != ep.title:
                # the name could not be read when the episode was first opened, or the site renamed it
                ep.title = title
                write_json(self._folder(site, vid) / "cues.json", {"title": title, "sha": sha, "cues": ep.cues, "zh": ep.zh, "auto": ep.auto})
            return {"cues": ep.cues, "lines": self._shown([ep.lines[i] for i in sorted(ep.lines)]), "seq": ep.seq}

    def _shown(self, lines):
        """Copies of the lines without the hidden words; what is kept in memory and on disk stays whole."""
        hidden = self.hidden()
        return [dict(r, items=visible_items(r["items"], hidden)) for r in lines]

    def sync(self, site, vid, start, end, since):
        with self.lock:
            ep = self._load(site, vid)
            if not ep:
                return None
            start = max(0, start)
            # replacing the range is what drops requests queued for a stretch the viewer has left
            ep.want = (start, min(end, len(ep.cues), start + MAX_RANGE))
            self.ticks += 1
            ep.touched = self.ticks
            jobs = self._pick()
            newer = sorted(i for i, n in ep.stamp.items() if n > since or since > ep.seq)
            reply = {"seq": ep.seq, "lines": self._shown([ep.lines[i] for i in newer]),
                     "error": "claude" if self.failures >= 2 else None}
        for job in jobs:
            self.run(job)
        return reply

    def _pick(self):
        """Requests to start now (lock held): the most recently asked-about episode first."""
        jobs = []
        if self.clock() < self.retry_at:
            return jobs
        for (site, _), ep in sorted(self.episodes.items(), key=lambda kv: -kv[1].touched):
            while self.in_flight < self.workers and (batch := ep.next_batch()):
                start, count = batch
                ep.busy.update(range(start, start + count))
                self.in_flight += 1
                jobs.append(functools.partial(self._work, site, ep, start, count))
        return jobs

    def _reference(self, site, ep, start, count):
        t0, t1 = ep.cues[start]["s"] - 2, ep.cues[start + count - 1]["e"] + 2
        said = "\n".join(z["text"] for z in ep.zh if t0 <= z["s"] <= t1)
        return ZH_REFERENCE.format(name=SITES[site], ref=said) if said else ""

    def _work(self, site, ep, start, count):
        # the lines whose ordinary form is asked for: every line of recognised speech, the ones in capitals
        loud = [i for i in range(start, start + count) if ep.bare or ep.capitals and shouted(ep.cues[i]["words"])]
        reference = self._reference(site, ep, start, count) + (RECOGNISED if ep.bare else CAPITALS if loud else "")
        try:
            # Now and then the capitals come back as they went: asked once more when that is most of them.
            for _ in range(2):
                got = self.annotate(ep.cues, start, count, ep.title, self.model, reference=reference,
                                    note=ASR_NOTE if ep.auto else OFFICIAL_NOTE, level=self.level())
                if 2 * sum("en" in self._record(ep.cues[i], i, got.get(i) or {}, ep.bare) for i in loud) >= len(loud):
                    break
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
            vid = next((v for (_, v), e in self.episodes.items() if e is ep), None)  # None: reset while this ran
            if ok and vid:
                records = {i: self._record(ep.cues[i], i, got.get(i) or {}, ep.bare) for i in range(start, start + count)}
                self._spill(ep.cues, got, records)
                for i in sorted(records):
                    ep.finish(records[i])
                write_json(self._folder(site, vid) / "lines.json", {str(i): r for i, r in ep.lines.items()})
            if ok:
                self.failures = 0
            elif self.clock() >= self.retry_at:  # requests already running when the wait began don't add to it
                self.failures += 1
                self.retry_at = self.clock() + BACKOFF[min(self.failures, len(BACKOFF)) - 1]
            jobs = self._pick()
        for job in jobs:
            self.run(job)

    @staticmethod
    def _spill(cues, got, records):
        """A phrase said over the end of a line ("not too" / "shabby") is marked in both lines: its
        beginning as the phrase, the rest in the next line as its continuation (`cont`), which the word
        list does not count again. Claude is asked for an item in each line with the same head; the
        second of such a pair becomes the continuation. Given instead as one item with the whole text,
        which _record finds in neither line, it is put into the lines of this request it runs through."""
        for i in sorted(records):
            for it in (got.get(i) or {}).get("items") or []:
                if not isinstance(it, dict):
                    continue
                text, head = str(it.get("text") or ""), str(it.get("head") or "").strip()
                if not head or locate(cues[i]["words"], text):
                    continue
                for j in (i, i - 1):  # given in the line where it begins, as asked, or in the one where it ends
                    span = locate_across(cues[j]["words"], cues[j + 1]["words"], text) if 0 <= j < len(cues) - 1 else None
                    if not span:
                        continue
                    item = {"head": head, "pos": str(it.get("pos") or ""), "ipa": str(it.get("ipa") or ""), "zh": str(it.get("zh") or "")}
                    if j in records:
                        records[j]["items"].append(dict(item, a=span[0], b=len(cues[j]["words"]) - 1))
                    if j + 1 in records:  # the continuation of a beginning that is marked; else all there is of it
                        records[j + 1]["items"].append(dict(item, a=0, b=span[1], **({"cont": True} if j in records else {})))
                    break
        for i, r in records.items():
            r["items"].sort(key=lambda x: x["a"])
            heads = {key(it["head"]) for it in r["items"]}  # not only at the line's end: "goes so" / "much further"
            for it in records.get(i + 1, {}).get("items", []):
                if it["a"] == 0 and key(it["head"]) in heads:
                    it["cont"] = True

    @staticmethod
    def _record(cue, i, ann, punctuated=False):
        items = []
        for it in ann.get("items") or []:
            if not isinstance(it, dict):
                continue
            span, head = locate(cue["words"], str(it.get("text") or "")), str(it.get("head") or "").strip()
            if span and head:
                items.append({"a": span[0], "b": span[1], "head": head, "pos": str(it.get("pos") or ""),
                              "ipa": str(it.get("ipa") or ""), "zh": str(it.get("zh") or "")})
        record = {"i": i, "zh": str(ann.get("zh") or ""), "items": sorted(items, key=lambda x: x["a"])}
        # the line in ordinary case, for one that came in capitals: taken only when nothing but the case
        # differs (for recognised speech: the case and the punctuation), so the word numbers of the items fit it too
        en = str(ann.get("en") or "").split()
        same = (lambda w: re.sub(r"[^a-z0-9]", "", w.lower())) if punctuated else str.lower
        if en != cue["words"] and [same(w) for w in en] == [same(w) for w in cue["words"]]:
            record["en"] = en
        return record
