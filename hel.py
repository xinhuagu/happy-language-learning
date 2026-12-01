"""Happy English Learning.

  uv run hel.py add  <video> [--srt subs.srt] [--start 0:10:00 --duration 300]
                                                                subtitles (.srt or Whisper) + annotate a video
  uv run hel.py add  <https://www.youtube.com/watch?v=...>      download a web video, then the same
  uv run hel.py serve                                           open the player in the browser
  uv run hel.py list                                            list processed videos
"""
import argparse
import difflib
import hashlib
import json
import os
import queue
import re
import shutil
import string
import subprocess
import sys
import threading
import time
import webbrowser
from urllib.parse import parse_qs, urlparse
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import learning
import stream
from annotate import REFERENCE, Declined, annotate_lines, locate, norm

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
WEB = ROOT / "web"

BROWSER_CONTAINERS = {".mp4", ".m4v", ".webm", ".mov"}
BROWSER_AUDIO = {"aac", "mp3", "opus", "vorbis", "flac"}
CHUNK = 30  # subtitle lines per LLM request


# ---------------------------------------------------------------- ffmpeg

def ffmpeg_exe():
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def run_ffmpeg(args):
    cmd = [ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-y", *args]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        sys.exit(f"ffmpeg failed:\n{r.stderr.strip()}")


def probe(path):
    """Return (duration_seconds, video_codec, [(codec, lang), ...audio streams])."""
    r = subprocess.run([ffmpeg_exe(), "-hide_banner", "-i", str(path)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    out = r.stderr
    dur = 0.0
    if m := re.search(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)", out):
        dur = int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3])
    vcodec, audio, subs = None, [], []
    for m in re.finditer(r"Stream #0:\d+(?:\[[^\]]*\])?(?:\((\w+)\))?: (Audio|Video|Subtitle): (\w+)", out):
        lang, kind, codec = m[1] or "", m[2], m[3]
        if kind == "Video" and vcodec is None:
            vcodec = codec
        elif kind == "Audio":
            audio.append((codec, lang))
        elif kind == "Subtitle":
            subs.append((codec, lang))
    return dur, vcodec, audio, subs


# ---------------------------------------------------------------- subtitles (.srt)

TEXT_SUBS = {"subrip", "ass", "ssa", "mov_text", "webvtt"}


def is_english(path):
    """False for a subtitle file in another language or a bilingual one. English text is nearly all
    ASCII in any encoding; Chinese (UTF-8 or GBK) and bilingual files are full of high bytes."""
    raw = Path(path).read_bytes()
    return bool(raw) and sum(b >= 0x80 for b in raw) / len(raw) < 0.1


def find_srt(src, subs, out):
    """English subtitles for the video: a sidecar .srt, else an embedded text track. None if neither."""
    for name in (f"{src.stem}.en.srt", f"{src.stem}.eng.srt", f"{src.stem}.srt"):
        sidecar = src.parent / name
        if sidecar.is_file():
            if is_english(sidecar):
                return sidecar
            print(f"  skipping {name}: not English")
    for n, (codec, lang) in enumerate(subs):
        if codec in TEXT_SUBS and lang.startswith("en"):
            srt = out / "embedded.srt"
            run_ffmpeg(["-i", str(src), "-map", f"0:s:{n}", str(srt)])
            if is_english(srt):  # tracks tagged English are sometimes bilingual; skip those
                return srt
            srt.unlink()
    return None


def srt_cues(path, start, length):
    raw = Path(path).read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", errors="replace")
    t0, t1 = start or 0, (start or 0) + length if length else float("inf")
    stamp = r"(\d+):(\d+):(\d+)[,.](\d+)"
    cues = []
    for block in re.split(r"\r?\n\s*\r?\n", text):
        m = re.search(stamp + r"\s*-->\s*" + stamp, block)
        if not m:
            continue
        g = [int(x) for x in m.groups()]
        s = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000
        e = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000
        body = re.sub(r"<[^>]+>|\{\\[^}]*\}|\[[^\]]*\]", "", block[m.end():])  # tags and [sound descriptions]
        body = re.sub(r"\\[hNn]", " ", body)  # ASS hard spaces / line breaks that survive conversion to .srt
        words = body.replace("♪", " ").split()
        if s < t0 or s >= t1 or not re.search(r"[A-Za-z]", " ".join(words)):
            continue
        # no per-word timing in an .srt: spread the words across the cue by length
        total, acc, wt = sum(len(w) + 1 for w in words), 0, []
        for w in words:
            wt.append(round(s - t0 + (e - s) * acc / total, 2))
            acc += len(w) + 1
        cues.append({"s": round(s - t0, 2), "e": round(e - t0, 2), "words": words, "wt": wt})
    return cues


def parse_time(s):
    if s is None:
        return None
    sec = 0.0
    for part in str(s).split(":"):
        sec = sec * 60 + float(part)
    return sec


# ---------------------------------------------------------------- transcription

def _add_cuda_dll_dirs():
    import site
    for sp in site.getsitepackages() + [site.getusersitepackages()]:
        for sub in ("nvidia/cublas/bin", "nvidia/cudnn/bin"):
            p = Path(sp) / sub
            if p.is_dir():
                os.add_dll_directory(str(p))
                os.environ["PATH"] = f"{p}{os.pathsep}{os.environ['PATH']}"


def transcribe(wav, model_name, duration):
    if os.name == "nt":
        _add_cuda_dll_dirs()
    from faster_whisper import WhisperModel, download_model

    # First use downloads the model (~3 GB for large-v3). Hugging Face connections get reset
    # intermittently on some networks; finished files are kept, so retrying resumes.
    for attempt in range(30):
        try:
            try:  # already downloaded: load from disk without touching the network
                model_dir = download_model(model_name, local_files_only=True)
            except Exception:
                model_dir = download_model(model_name)
            break
        except Exception as e:
            print(f"  model download interrupted ({type(e).__name__}), retrying...")
            time.sleep(2)
    else:
        sys.exit("Could not download the Whisper model from Hugging Face.")

    # 16 kHz mono PCM written by ffmpeg; read it directly rather than through faster-whisper's PyAV decoder
    import wave
    import numpy as np
    with wave.open(str(wav)) as f:
        samples = np.frombuffer(f.readframes(f.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0

    def run(device, compute):
        model = WhisperModel(model_dir, device=device, compute_type=compute)
        segments, _ = model.transcribe(samples, language="en", word_timestamps=True,
                                       vad_filter=True, condition_on_previous_text=False)
        words = []
        for seg in segments:
            for w in seg.words or []:
                text = w.word.strip()
                if text:
                    words.append([text, round(w.start, 2), round(w.end, 2)])
            pct = f"{seg.end / duration:4.0%}" if duration else f"{seg.end:.0f}s"
            print(f"\r  transcribing {pct}", end="", flush=True)
        print()
        return words

    try:
        return run("cuda", "float16")
    except Exception as e:  # missing CUDA libs, unsupported GPU, ...
        print(f"\n  GPU transcription failed ({e}); falling back to CPU (slow).")
        return run("cpu", "int8")


def build_cues(words):
    """Group timed words into subtitle lines at sentence ends, long pauses, or length limits."""
    cues, cur = [], []

    def flush():
        if cur:
            cues.append({"s": cur[0][1], "e": cur[-1][2], "words": [w[0] for w in cur],
                         "wt": [w[1] for w in cur]})
            cur.clear()

    for k, w in enumerate(words):
        cur.append(w)
        length = sum(len(x[0]) + 1 for x in cur)
        gap = words[k + 1][1] - w[2] if k + 1 < len(words) else 0
        last = w[0]
        if (re.search(r"[.?!][\"')\]]*$", last) and length >= 12
                or length >= 60 and last[-1] in ",;:"
                or length >= 84
                or gap > 1.5):
            flush()
    flush()
    return cues


# ---------------------------------------------------------------- annotation (prompt and Claude call: annotate.py)

def annotate_chunk(k, cues, start, title, model, cache_dir, ref=None, level=""):
    cache = cache_dir / f"{k:04d}.json"
    if cache.exists():
        return json.loads(cache.read_text("utf-8"))
    chunk = cues[start:start + CHUNK]
    count = len(chunk)
    # a second transcript of the same stretch of audio, if there is one, for cross-checking
    heard = " ".join(w for t, w in ref or [] if chunk[0]["s"] - 2 <= t <= chunk[-1]["e"] + 2)
    try:
        best = annotate_lines(cues, start, count, title, model, REFERENCE.format(ref=heard) if heard else "", level=level)
    except Declined:
        # Claude would not translate this passage. That is its call and it is not worked around (no
        # re-asking in smaller pieces): the video still gets processed, with these lines in English only.
        best = {}
    out = [best.get(i, {"i": i, "zh": "", "items": []}) for i in range(start, start + count)]
    cache.write_text(json.dumps(out, ensure_ascii=False), "utf-8")
    return out


def retime(old, wt, new, s, e):
    """Word start times for a corrected line: words that were kept keep their time, changed words are
    spread evenly between their neighbours."""
    times = [None] * len(new)
    matcher = difflib.SequenceMatcher(a=[norm(w) for w in old], b=[norm(w) for w in new], autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            times[j1:j2] = wt[i1:i2]
    j = 0
    while j < len(new):
        if times[j] is not None:
            j += 1
            continue
        k = j
        while k < len(new) and times[k] is None:
            k += 1
        lo, hi = (times[j - 1] if j else s), (times[k] if k < len(new) else e)
        first = 1 if j else 0  # after a kept word, the first changed word starts later than it
        for d in range(k - j):
            times[j + d] = round(lo + (hi - lo) * (d + first) / (k - j + first), 2)
        j = k
    return times


def assemble(cues, annotated):
    """Merge LLM output into cues and build the per-video word list."""
    entries, index, dropped, corrected = [], {}, 0, 0
    for cue, ann in zip(cues, annotated):
        cue["zh"] = ann.get("zh", "")
        fixed = (ann.get("en") or "").split()
        if fixed and fixed != cue["words"]:
            same = difflib.SequenceMatcher(a=[norm(w) for w in cue["words"]], b=[norm(w) for w in fixed],
                                           autojunk=False).ratio()
            if same >= 0.6:  # accept corrections of a few words, not rewrites of the line
                cue["wt"] = retime(cue["words"], cue["wt"], fixed, cue["s"], cue["e"])
                cue["words"] = fixed
                corrected += 1
        items = []
        for it in ann.get("items") or []:
            span = locate(cue["words"], it.get("text", ""))
            head = (it.get("head") or it.get("text") or "").strip()
            if not span or not head:
                dropped += 1
                continue
            key = learning.key(head)
            if key not in index:
                index[key] = len(entries)
                entries.append({"head": head, "pos": it.get("pos", ""), "ipa": it.get("ipa", ""),
                                "zh": it.get("zh", ""), "count": 0})
            e = index[key]
            items.append({"a": span[0], "b": span[1], "t": cue["wt"][span[0]], "e": e,
                          "n": entries[e]["count"], "zh": it.get("zh", "")})
            entries[e]["count"] += 1
        items.sort(key=lambda x: x["a"])
        cue["items"] = items
        del cue["wt"]
    return entries, dropped, corrected


# ---------------------------------------------------------------- commands

def video_id(src, start=None, length=None, srt=None, asr=False):
    """Library id of a local video; the defaults are what the web page uses when it adds one."""
    tag = f"{src}|{start}|{length}|{srt}|{asr}"
    return re.sub(r"[^A-Za-z0-9]+", "-", src.stem).strip("-")[:40] + "-" + hashlib.sha1(tag.encode()).hexdigest()[:6]


def ytdlp_cmd():
    cmd = [sys.executable, "-m", "yt_dlp", "--no-playlist", "--ffmpeg-location", ffmpeg_exe()]
    # YouTube needs a JavaScript runtime to solve its download challenges; without one yt-dlp runs in a
    # degraded mode where downloads get cut off with "HTTP Error 403". Only deno is on by default.
    if not shutil.which("deno") and shutil.which("node"):
        cmd += ["--js-runtimes", "node"]
    return cmd


def web_info(url):
    """yt-dlp's description of a web video (title, duration, available subtitles...), nothing downloaded."""
    r = subprocess.run([*ytdlp_cmd(), "-J", "--", url], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip()[-600:])
    return json.loads(r.stdout)


def english_subs(info):
    """'manual' (made by the uploader: used as is), 'auto' (YouTube's machine captions: unpunctuated,
    so Whisper is used instead) or 'none'."""
    english = lambda langs: any(k == "en" or k.startswith("en-") for k in langs or {})
    return "manual" if english(info.get("subtitles")) else "auto" if english(info.get("automatic_captions")) else "none"


def auto_captions(url, out):
    """YouTube's machine captions as [(seconds, word), ...]: a second, independent transcript used to
    cross-check Whisper. Empty when the video has none."""
    found = lambda: sorted(out.glob("auto.*.json3"), key=lambda f: ("orig" not in f.name, f.name))
    if not found():
        subprocess.run([*ytdlp_cmd(), "--skip-download", "--write-auto-subs", "--sub-langs", "en-orig,en",
                        "--sub-format", "json3", "-o", str(out / "auto"), "--", url], capture_output=True)
    if not found():
        return []
    words = []
    for event in json.loads(found()[0].read_text("utf-8")).get("events", []):
        for seg in event.get("segs") or []:
            at = (event.get("tStartMs", 0) + seg.get("tOffsetMs", 0)) / 1000
            words += [(at, w) for w in seg.get("utf8", "").split()]
    return words


def fetch_web_video(a):
    """Download a web video (YouTube etc.) and its English subtitles, if it has any, into the library."""
    if a.start or a.duration:
        sys.exit("--start/--duration are not supported for web videos.")
    ytdlp = ytdlp_cmd()
    print("  fetching video info...", flush=True)
    try:
        info = web_info(a.video)
    except RuntimeError as e:
        sys.exit(f"Could not read that video:\n{e}")
    site = re.sub(r"[^a-z0-9]", "", info.get("extractor_key", "web").lower())
    vid = ("yt" if site == "youtube" else site) + "-" + re.sub(r"[^A-Za-z0-9_-]", "-", str(info["id"]))
    out = DATA / vid
    out.mkdir(parents=True, exist_ok=True)
    print(f"[{vid}] title: {info.get('title', vid)}", flush=True)

    def downloaded():
        return next((f for f in sorted(out.glob("video.*")) if f.suffix.lower() in VIDEO_EXT), None)

    attempts = 0
    while not downloaded():
        # H.264 + AAC in mp4 (what every browser plays), up to 1080p; uploader-made English subtitles only.
        # Auto-generated captions are skipped on purpose: Whisper does better.
        proc = subprocess.Popen(
            [*ytdlp, "--newline", "-f", "bv*[vcodec^=avc1][height<=1080]+ba[ext=m4a]/b[ext=mp4]/b",
             "--merge-output-format", "mp4", "--write-subs", "--sub-langs", "en.*", "--convert-subs", "srt",
             "-o", str(out / "video.%(ext)s"), "--", a.video],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
        tail = []
        for line in proc.stdout:
            tail = (tail + [line.strip()])[-6:]
            if m := re.match(r"\[download\]\s+([\d.]+)%", line):
                print(f"\r  downloading {float(m[1]):3.0f}%", end="", flush=True)
        print()
        attempts += 1
        if proc.wait() != 0 or not downloaded():
            if attempts == 3:
                sys.exit("Download failed:\n" + "\n".join(tail))
            print("  download interrupted, retrying...", flush=True)
            time.sleep(3)
    if not a.srt and not a.asr:
        subs = sorted(out.glob("video.*.srt"), key=lambda f: (f.name != "video.en.srt", f.name))
        if subs:
            a.srt = str(subs[0])
    # no uploader subtitles (or --asr): Whisper will transcribe, with YouTube's own captions as a cross-check
    ref = [] if a.srt else auto_captions(a.video, out)
    return {"id": vid, "dir": out, "file": downloaded(), "title": info.get("title", vid),
            "url": info.get("webpage_url", a.video), "ref": ref}


def cmd_add(a):
    web = fetch_web_video(a) if re.match(r"https?://", a.video) else None
    src = web["file"] if web else Path(a.video).expanduser().resolve()
    if not src.is_file():
        sys.exit(f"Not a file: {src}")
    start, length = parse_time(a.start), parse_time(a.duration)
    clip = start is not None or length is not None
    vid = video_id(src, start, length, a.srt, a.asr)
    out = DATA / vid
    if web:
        vid, out = web["id"], web["dir"]
    if a.force and out.is_dir():
        for stale in (out / "cues.json", out / "embedded.srt"):  # data.json stays until the new one is written
            stale.unlink(missing_ok=True)
        shutil.rmtree(out / "chunks", ignore_errors=True)
    (out / "chunks").mkdir(parents=True, exist_ok=True)
    title = a.title or (web["title"] if web else src.stem)

    total, vcodec, audio, subs = probe(src)
    if not audio:
        sys.exit("No audio track found.")
    track = a.audio_track
    if track is None:
        track = next((i for i, (_, lang) in enumerate(audio) if lang.startswith("en")), 0)
    print(f"[{vid}] video={vcodec}  audio tracks={audio}  using track {track}")
    seek = (["-ss", str(start)] if start else []) + (["-t", str(length)] if length else [])
    duration = min(length or total, total - (start or 0)) if total else (length or 0)

    # 1. English subtitle lines: from an .srt when there is one, otherwise local speech recognition
    cfile = out / "cues.json"
    if cfile.exists():
        cues = json.loads(cfile.read_text("utf-8"))
    else:
        srt = None if a.asr else (Path(a.srt).expanduser() if a.srt else find_srt(src, subs, out))
        if srt:
            if not srt.is_file():
                sys.exit(f"Subtitle file not found: {srt}")
            if not is_english(srt):
                sys.exit(f"That subtitle file is not English: {srt}")
            print(f"  using subtitles: {srt}")
            cues = srt_cues(srt, start, length)
        else:
            print("  no English .srt found -> recognising speech locally with Whisper")
            wav = out / "audio.wav"
            run_ffmpeg([*seek, "-i", str(src), "-map", f"0:a:{track}", "-vn", "-ac", "1", "-ar", "16000", str(wav)])
            cues = build_cues(transcribe(wav, a.whisper, duration))
            wav.unlink()
        if not cues:
            sys.exit("No English lines found.")
        cfile.write_text(json.dumps(cues, ensure_ascii=False), "utf-8")
    print(f"  {len(cues)} subtitle lines")

    # 2. translation + word selection
    level = learning.level_note(learning.Marks(DATA / "word-feedback.json").examples())  # read once per run
    starts = list(range(0, len(cues), CHUNK))
    done = [0]
    lock = threading.Lock()

    def work(k):
        res = annotate_chunk(k, cues, starts[k], title, a.model, out / "chunks", web["ref"] if web else None, level)
        with lock:
            done[0] += 1
            print(f"\r  annotating {done[0]}/{len(starts)}", end="", flush=True)
        return res

    with ThreadPoolExecutor(a.jobs) as pool:
        annotated = [c for chunk in pool.map(work, range(len(starts))) for c in chunk]
    print()
    entries, dropped, corrected = assemble(cues, annotated)
    if corrected:
        print(f"  {corrected} lines corrected against YouTube's captions")
    blank = sum(1 for c in cues if not c["zh"])
    if blank:
        print(f"  {blank} lines left untranslated (Claude declined or skipped them)")

    # 3. a file the browser can play
    playable = src
    if clip or src.suffix.lower() not in BROWSER_CONTAINERS or audio[track][0] not in BROWSER_AUDIO:
        playable = out / "video.mp4"
        if not playable.exists():
            print("  preparing browser-playable mp4 (video copied, audio -> AAC)...")
            part = out / "video.part.mp4"
            expected = src.stat().st_size * (duration / total if total else 1)  # video is copied, so about the same size
            stop = threading.Event()

            def report():
                while not stop.wait(1):
                    if part.exists():
                        print(f"\r  converting {min(99, int(part.stat().st_size * 100 / expected)):3d}%", end="", flush=True)

            threading.Thread(target=report, daemon=True).start()
            tagv = ["-tag:v", "hvc1"] if vcodec == "hevc" else []
            try:
                run_ffmpeg([*seek, "-i", str(src), "-map", "0:v:0", "-map", f"0:a:{track}", "-c:v", "copy", *tagv,
                            "-c:a", "aac", "-b:a", "192k", "-ac", "2", "-movflags", "+faststart", str(part)])
            finally:
                stop.set()
            part.replace(playable)
            print()

    data = {"id": vid, "title": title, "kind": "web" if web else "local",
            "source": web["url"] if web else str(src), "video": str(playable),
            "duration": round(duration, 1), "cues": cues, "entries": entries}
    (out / "data.json").write_text(json.dumps(data, ensure_ascii=False), "utf-8")
    note = f" ({dropped} items dropped: text not found in line)" if dropped else ""
    print(f"  done: {len(entries)} words/phrases{note}\n  watch it:  uv run hel.py serve")


def library():
    items = []
    for f in DATA.glob("*/data.json"):
        d = json.loads(f.read_text("utf-8"))
        folder, video, kind = f.parent, Path(d["video"]), d.get("kind", "local")
        size = sum(x.stat().st_size for x in folder.rglob("*") if x.is_file())
        copy = video.is_file() and video.parent == folder  # a converted copy kept inside the library
        # The copy of a local video can be dropped to save space and rebuilt later, provided the original
        # is still on disk and the video was added whole (a clip made with --start gets another id).
        source = Path(d["source"])
        rebuildable = kind == "local" and source.is_file() and video_id(source) == d["id"]
        items.append({"id": d["id"], "title": d["title"], "duration": d["duration"],
                      "words": len(d["entries"]), "lines": len(d["cues"]), "gb": round(size / 2**30, 1),
                      "kind": kind, "source": d["source"], "added": folder.stat().st_ctime,
                      "playable": video.is_file(), "rebuildable": rebuildable, "releasable": copy and rebuildable,
                      "video_gb": round(video.stat().st_size / 2**30, 1) if copy else 0})
    return sorted(items, key=lambda i: i["added"], reverse=True)


def cmd_list(a):
    for it in library():
        print(f"{it['id']:50} {it['words']:4} words  {it['duration'] / 60:6.1f} min  {it['title']}")


# ---------------------------------------------------------------- web UI: pick a video from disk, process it

VIDEO_EXT = {".mp4", ".mkv", ".mov", ".m4v", ".webm", ".avi", ".ts", ".wmv", ".flv"}
JOBS = []                  # every job started from the page since the server came up, oldest first
JOB_QUEUE = queue.Queue()  # processed one at a time


def processed():
    """{source video path: id} for everything in the library."""
    done = {}
    for f in DATA.glob("*/data.json"):
        d = json.loads(f.read_text("utf-8"))
        done[d["source"]] = d["id"]
    return done


STAGES = [  # output line of `hel.py add` -> (stage shown on the page, has a percentage)
    (r"fetching video info", "读取视频信息"),
    (r"downloading\s+(\d+)%", "下载视频"),
    (r"download interrupted", "下载中断，正在重试"),
    (r"transcribing\s+(\d+)%", "识别语音"),
    (r"annotating (\d+)/(\d+)", "翻译和选词"),
    (r"converting\s+(\d+)%", "生成可播放的视频"),
    (r"using subtitles", "读取字幕"),
    (r"no English \.srt", "准备识别语音"),
    (r"model download", "下载语音识别模型"),
    (r"preparing browser-playable", "生成可播放的视频"),
]


def read_progress(job, line):
    for pattern, stage in STAGES:
        if m := re.search(pattern, line):
            nums = [int(g) for g in m.groups()]
            job["stage"] = stage
            job["detail"] = f"{nums[0]}/{nums[1]}" if len(nums) == 2 else ""
            job["pct"] = (nums[0] * 100 // nums[1] if len(nums) == 2 else nums[0]) if nums else None
            return


def browse(path):
    """Folders and video files in `path`; with no path, the drives."""
    if not path:
        if os.name != "nt":
            path = "/"
        else:
            dirs = [{"name": f"{c}:", "path": f"{c}:\\"} for c in string.ascii_uppercase if os.path.exists(f"{c}:\\")]
            videos_dir = Path.home() / "Videos"
            if videos_dir.is_dir():
                dirs.insert(0, {"name": "视频文件夹", "path": str(videos_dir)})
            return {"path": "", "parent": None, "dirs": dirs, "videos": []}
    p = Path(path)
    done = processed()
    dirs, videos = [], []
    with os.scandir(p) as it:
        for e in it:
            if e.name.startswith(("$", ".")) or e.name == "System Volume Information":
                continue
            try:
                if e.is_dir():
                    dirs.append({"name": e.name, "path": e.path})
                elif Path(e.name).suffix.lower() in VIDEO_EXT:
                    videos.append({"name": e.name, "path": e.path, "gb": round(e.stat().st_size / 2**30, 1),
                                   "id": done.get(str(Path(e.path).resolve()))})
            except OSError:
                continue
    key = lambda x: x["name"].lower()
    parent = "" if p.parent == p else str(p.parent)
    return {"path": str(p), "parent": parent if (parent or os.name == "nt") else None,
            "dirs": sorted(dirs, key=key), "videos": sorted(videos, key=key)}


PROCS = {}  # job number -> the running `hel.py add` process


def cancel_job(job):
    """Stop a queued or running job. The worker thread finishes the bookkeeping for a running one."""
    if job["state"] in ("queued", "error"):  # for a failed job this just clears it from the page
        job["state"] = "cancelled"
    elif job["state"] == "running":
        job["state"] = "cancelling"
        proc = PROCS.get(job["n"])
        if proc and os.name == "nt":  # the whole tree: python, ffmpeg, yt-dlp, claude
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
        elif proc:
            os.killpg(proc.pid, 15)


def queue_job(target, name, force):
    job = {"n": len(JOBS), "path": target, "name": name, "state": "queued", "status": "", "id": None,
           "force": force, "stage": "", "detail": "", "pct": None}
    JOBS.append(job)
    JOB_QUEUE.put(job)
    return job


def discard_partial(job):
    """After a cancel: drop what the unfinished job left behind. A video that never made it into the
    library is removed entirely; one that was already there keeps its data and only loses temp files."""
    folder = DATA / job["id"] if job["id"] else None
    if not folder or not folder.is_dir():
        return
    if not (folder / "data.json").is_file():
        shutil.rmtree(folder, ignore_errors=True)
        return
    for f in (folder / "audio.wav", folder / "video.part.mp4"):
        f.unlink(missing_ok=True)


def job_worker():
    """Run `hel.py add <video>` for each queued job, keeping its latest output line as the status."""
    while True:
        job = JOB_QUEUE.get()
        if job["state"] != "queued":  # cancelled while waiting
            continue
        job["state"] = "running"
        try:
            env = dict(os.environ, PYTHONUNBUFFERED="1")
            proc = subprocess.Popen([sys.executable, str(ROOT / "hel.py"), "add", job["path"],
                                     *(["--force"] if job["force"] else [])],
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env, cwd=ROOT,
                                    start_new_session=os.name != "nt")
            PROCS[job["n"]] = proc
            buf = b""
            while ch := proc.stdout.read(1):
                if ch not in b"\r\n":
                    buf += ch
                    continue
                line, buf = buf.decode("utf-8", "replace").strip(), b""
                if line:
                    job["status"] = line
                    read_progress(job, line)
                    if m := re.match(r"\[([A-Za-z0-9_-]+)\](?: title: (.+))?", line):
                        job["id"] = m[1]
                        job["name"] = m[2] or job["name"]  # a web video is queued by URL; show its title once known
            code = proc.wait()
            if job["state"] == "cancelling":
                time.sleep(1)  # let the killed processes let go of their files
                discard_partial(job)
                job["state"] = "cancelled"
            else:
                job["state"] = "done" if code == 0 else "error"
        except Exception as e:
            job["state"], job["status"] = "error", str(e)
        finally:
            PROCS.pop(job["n"], None)


STREAM = None  # stream.Store while the server runs
MARKS = None  # learning.Marks while the server runs
EXTENSION_ORIGIN = "chrome-extension://ejplffnkhjbhhckfgadbaknkpdapknmp"  # fixed by "key" in extension/manifest.json
MAX_STREAM_BODY = 8 * 2**20  # the subtitle files of a long film come to well under 1 MB

MIME = {".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/mp4", ".webm": "video/webm"}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def send_bytes(self, body, ctype, status=200):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def send_file(self, path):
        size = path.stat().st_size
        start, end, status = 0, size - 1, 200
        if m := re.match(r"bytes=(\d*)-(\d*)", self.headers.get("Range", "")):
            if m[1]:
                start, end = int(m[1]), min(int(m[2]) if m[2] else size - 1, size - 1)
            elif m[2]:
                start = max(0, size - int(m[2]))
            if start > end:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            status = 206
        self.send_response(status)
        self.send_header("Content-Type", MIME.get(path.suffix.lower(), "application/octet-stream"))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        left = end - start + 1
        try:
            with open(path, "rb") as f:
                f.seek(start)
                while left > 0:
                    buf = f.read(min(1 << 20, left))
                    if not buf:
                        break
                    self.wfile.write(buf)
                    left -= len(buf)
        except (ConnectionError, OSError):
            pass  # the browser aborts range requests whenever the user seeks

    def local_only(self, extension=False):
        """Refuse requests that don't address this server by its loopback name (DNS rebinding) or that
        come from another site's page; the API can list folders and start jobs. The extension's calls come
        from its background page, so those also accept its origin."""
        host = self.headers.get("Host", "").rsplit(":", 1)[0]
        origin = self.headers.get("Origin")
        ok = host in ("127.0.0.1", "localhost") and (origin is None or urlparse(origin).hostname in ("127.0.0.1", "localhost")
                                                     or extension and origin == EXTENSION_ORIGIN)
        if not ok:
            self.send_bytes(b"forbidden", "text/plain", 403)
        return ok

    def send_json(self, obj, status=200):
        self.send_bytes(json.dumps(obj, ensure_ascii=False).encode(), "application/json", status)

    def stream_api(self):
        """Streaming mode: the extension registers a video's subtitles (open), then keeps saying which
        lines it is about to need and collects the ones that are ready (sync). A word-list mark (vote)
        comes from the same page."""
        if not self.local_only(extension=True):
            return
        if self.path not in ("/api/stream/open", "/api/stream/sync", "/api/words/vote") or STREAM is None or MARKS is None:
            return self.send_bytes(b"not found", "text/plain", 404)
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_STREAM_BODY:
                self.close_connection = True  # the body is left unread
                return self.send_json({"error": "too large"}, 413)
            body = json.loads(self.rfile.read(length))
            if self.path == "/api/words/vote":
                # the viewer marked a word in the list: worth learning ("up"), too easy ("down"), or took the mark back
                source = body.get("source", "")
                if not isinstance(source, str) or len(source) > 120:
                    raise ValueError("source")
                MARKS.set(body["head"], body["vote"], body.get("pos"), body.get("zh"), source)
                return self.send_json({"votes": MARKS.votes()})
            site, vid = body.get("site"), body.get("id")
            if site not in stream.SITES or not stream.valid_id(vid):
                raise ValueError("site or id")  # the id names a folder
            if self.path == "/api/stream/open":
                title, en, zh, heard = body.get("title") or "", body["en"], body.get("zh"), body.get("heard")
                if not isinstance(title, str) or not isinstance(en, str) or not all(x is None or isinstance(x, str) for x in (zh, heard)):
                    raise ValueError("types")
                reply = dict(STREAM.open(site, vid, title, en, zh, heard, auto=body.get("auto") is True), votes=MARKS.votes())
            else:
                span = [body[k] for k in ("start", "end", "since")]
                if any(type(n) is not int for n in span):
                    raise ValueError("types")
                reply = STREAM.sync(site, vid, *span)
                if reply is None:  # never opened, or opened before this folder was deleted: the page opens it again
                    return self.send_json({"error": "unknown"}, 404)
        except (ValueError, KeyError, TypeError, AttributeError):  # AttributeError: the body is JSON but not an object
            return self.send_json({"error": "bad request"}, 400)
        self.send_json(reply)

    def do_POST(self):
        if self.path.startswith(("/api/stream/", "/api/words/")):
            return self.stream_api()
        if not self.local_only():
            return
        if self.path not in ("/api/add", "/api/delete", "/api/release", "/api/cancel", "/api/retry") or self.headers.get("Content-Type") != "application/json":
            return self.send_bytes(b"not found", "text/plain", 404)
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
        busy = lambda j: j["state"] in ("queued", "running", "cancelling")
        if self.path == "/api/cancel":
            job = next((j for j in JOBS if j["n"] == body.get("n")), None)
            if not job:
                return self.send_json({"error": "not found"}, 404)
            cancel_job(job)
            return self.send_json(job)
        if self.path == "/api/retry":  # run a failed job again; the failed attempt leaves the list
            job = next((j for j in JOBS if j["n"] == body.get("n") and j["state"] == "error"), None)
            if not job:
                return self.send_json({"error": "not found"}, 404)
            job["state"] = "cancelled"
            return self.send_json(queue_job(job["path"], job["name"], job["force"]))
        if self.path == "/api/delete":
            # removes this tool's own output for one video (subtitles, word list, converted mp4);
            # the original video file is never touched
            vid = str(body.get("id", ""))
            folder = DATA / vid
            if not re.fullmatch(r"[A-Za-z0-9_-]+", vid) or not (folder / "data.json").is_file():
                return self.send_json({"error": "not found"}, 404)
            if any(busy(j) and j["id"] == vid for j in JOBS):
                return self.send_json({"error": "正在处理中，等它完成后再删除"}, 409)
            try:
                shutil.rmtree(folder)
            except OSError:
                return self.send_json({"error": "文件正在使用中，先关掉它的播放页面再删除"}, 409)
            return self.send_json({"deleted": vid})
        if self.path == "/api/release":
            # frees disk space: removes only the converted mp4 copy of a local video. Subtitles, translation
            # and word list stay, and the copy can be rebuilt from the original file later.
            item = next((i for i in library() if i["id"] == body.get("id")), None)
            if not item or not item["releasable"]:
                return self.send_json({"error": "这个视频没有可释放的副本"}, 400)
            if any(busy(j) and j["id"] == item["id"] for j in JOBS):
                return self.send_json({"error": "正在处理中，等它完成后再释放"}, 409)
            try:
                (DATA / item["id"] / "video.mp4").unlink()
            except OSError:
                return self.send_json({"error": "文件正在使用中，先关掉它的播放页面再释放"}, 409)
            return self.send_json({"released": item["id"]})
        if url := body.get("url"):  # a web video (YouTube etc.): downloaded first, then processed like a local one
            if not isinstance(url, str) or not re.fullmatch(r"https?://\S+", url):
                return self.send_json({"error": "not a url"}, 400)
            target, name = url, url
            m = re.search(r"(?:[?&]v=|youtu\.be/|/shorts/|/embed/|/live/)([A-Za-z0-9_-]{11})", url)
            existing = f"yt-{m[1]}" if m and (DATA / f"yt-{m[1]}" / "data.json").is_file() else None
        else:
            video = Path(body.get("path", ""))
            if not video.is_file() or video.suffix.lower() not in VIDEO_EXT:
                return self.send_json({"error": "not a video file"}, 400)
            target, name = str(video), video.name
            existing = processed().get(str(video.resolve()))
        if any(j["path"] == target and busy(j) for j in JOBS):
            return self.send_json({"error": "already queued"}, 409)
        force = bool(body.get("force"))
        # the page asks before redoing a video that is already in the library; "restore" only rebuilds a
        # released mp4 copy (subtitles and translation are cached, so nothing is redone)
        if existing and not force and not body.get("restore"):
            return self.send_json({"error": "exists", "id": existing}, 409)
        self.send_json(queue_job(target, name, force))

    def do_GET(self):
        if not self.local_only():
            return
        url = urlparse(self.path)
        path = url.path
        if path == "/api/browse":
            try:
                return self.send_json(browse(parse_qs(url.query).get("path", [""])[0]))
            except OSError as e:
                return self.send_json({"error": e.strerror or str(e)}, 400)
        if path == "/api/jobs":
            return self.send_json(JOBS)
        if path == "/api/webinfo":  # what the page shows before a web video is downloaded
            link = parse_qs(url.query).get("url", [""])[0]
            if not re.fullmatch(r"https?://\S+", link):
                return self.send_json({"error": "not a url"}, 400)
            try:
                info = web_info(link)
            except RuntimeError:
                return self.send_json({"error": "unreadable"}, 502)
            done = info.get("extractor_key") == "Youtube" and (DATA / f"yt-{info['id']}" / "data.json").is_file()
            return self.send_json({"title": info.get("title", ""), "minutes": round((info.get("duration") or 0) / 60),
                                   "subs": english_subs(info), "exists": done})
        if path == "/":
            return self.send_bytes((WEB / "index.html").read_bytes(), "text/html; charset=utf-8")
        if path == "/api/words" and MARKS is not None:
            return self.send_json({"words": MARKS.listing()})
        if path == "/api/library":
            return self.send_bytes(json.dumps(library(), ensure_ascii=False).encode(), "application/json")
        if m := re.fullmatch(r"/(api/data|video)/([A-Za-z0-9_-]+)", path):
            f = DATA / m[2] / "data.json"
            if f.is_file():
                if m[1] == "api/data":
                    raw = f.read_bytes()
                    if MARKS is not None:
                        try:  # words marked too easy are left out; unreadable data is answered as it is
                            raw = json.dumps(dict(learning.without_hidden(json.loads(raw), MARKS.hidden()), votes=MARKS.votes()),
                                             ensure_ascii=False).encode()
                        except (ValueError, KeyError, TypeError, AttributeError):
                            pass
                    return self.send_bytes(raw, "application/json")
                video = Path(json.loads(f.read_text("utf-8"))["video"])
                if video.is_file():
                    return self.send_file(video)
        self.send_bytes(b"not found", "text/plain", 404)


def make_stream(data_dir, marks, **kw):
    """The store for streamed videos, wired to the word marks: marked-too-easy words are not handed out,
    and the marks go into every request to Claude as examples of the learner's level."""
    return stream.Store(data_dir, hidden=marks.hidden, level=lambda: learning.level_note(marks.examples()), **kw)


def cmd_serve(a):
    global STREAM, MARKS
    DATA.mkdir(exist_ok=True)
    MARKS = learning.Marks(DATA / "word-feedback.json")
    STREAM = make_stream(DATA, MARKS)
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), Handler)
    for _ in range(max(1, a.parallel)):  # each worker takes the next queued video
        threading.Thread(target=job_worker, daemon=True).start()
    url = f"http://127.0.0.1:{a.port}/"
    print(f"Happy English Learning: {url}   (Ctrl+C to stop)")
    if not a.no_browser:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


def main():
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(encoding="utf-8", errors="replace")
    DATA.mkdir(exist_ok=True)
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    p = argparse.ArgumentParser(description="Happy English Learning")
    sub = p.add_subparsers(dest="cmd", required=True)
    ad = sub.add_parser("add", help="transcribe and annotate a video")
    ad.add_argument("video")
    ad.add_argument("--title")
    ad.add_argument("--start", help="start offset, seconds or h:mm:ss (process only a clip)")
    ad.add_argument("--duration", help="clip length, seconds or h:mm:ss")
    ad.add_argument("--srt", help="English .srt to use (default: <video>.srt / .en.srt next to the video, or an embedded track)")
    ad.add_argument("--asr", action="store_true", help="ignore subtitles and transcribe the audio with Whisper")
    ad.add_argument("--force", action="store_true", help="redo subtitles, translation and word selection from scratch")
    ad.add_argument("--audio-track", type=int, help="audio track index (default: first English track)")
    ad.add_argument("--model", default="sonnet", help="Claude model for translation/word selection")
    ad.add_argument("--whisper", default="large-v3", help="faster-whisper model")
    ad.add_argument("--jobs", type=int, default=4, help="parallel Claude requests")
    ad.set_defaults(fn=cmd_add)
    sv = sub.add_parser("serve", help="open the player")
    sv.add_argument("--port", type=int, default=8765)
    sv.add_argument("--parallel", type=int, default=2,
                    help="videos processed at the same time (each also runs up to --jobs Claude requests)")
    sv.add_argument("--no-browser", action="store_true")
    sv.set_defaults(fn=cmd_serve)
    sub.add_parser("list", help="list processed videos").set_defaults(fn=cmd_list)
    a = p.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
