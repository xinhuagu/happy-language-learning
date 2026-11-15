"""Happy English Learning.

  uv run hel.py add  <video> [--srt subs.srt] [--start 0:10:00 --duration 300]
                                                                subtitles (.srt or Whisper) + annotate a video
  uv run hel.py serve                                           open the player in the browser
  uv run hel.py list                                            list processed videos
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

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


def find_srt(src, subs, out):
    """English subtitles for the video: a sidecar .srt, else an embedded text track. None if neither."""
    for name in (f"{src.stem}.en.srt", f"{src.stem}.eng.srt", f"{src.stem}.srt"):
        if (src.parent / name).is_file():
            return src.parent / name
    for n, (codec, lang) in enumerate(subs):
        if codec in TEXT_SUBS and lang.startswith("en"):
            srt = out / "embedded.srt"
            run_ffmpeg(["-i", str(src), "-map", f"0:s:{n}", str(srt)])
            # tracks tagged English are sometimes bilingual (English + Chinese on each line); skip those
            if len(re.findall(r"[一-鿿]", srt.read_text("utf-8", errors="replace"))) < 50:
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


# ---------------------------------------------------------------- annotation (Claude Code CLI)

SYSTEM = ("You are an expert English teacher for Chinese-speaking learners and a professional "
          "English-to-Chinese subtitle translator. You reply with a single JSON object and nothing else.")

PROMPT = """视频：《{title}》。下面是按时间顺序的英文字幕行（语音识别所得，个别词可能识别有误，请按上下文理解）。

任务：
1. 把每一行翻译成自然、口语化的简体中文字幕（zh）。一句话被拆成多行时，各行译文要能连起来读。
2. 为一位有一定英语基础（约 B2 水平）的学习者，从每行中挑出值得学的词或词组（items），每行 0–3 个：
   进阶词汇（B2/C1 及以上）、短语动词、习语、固定搭配、俚语、地道的口语表达。
   不要选基础词（如 important, decide, problem），不要选人名、地名、品牌名。宁缺毋滥，但不要漏掉地道的短语和习语。

每个 item 的字段：
- text：该行中的原文片段，必须与行内文字逐字一致（连续的词，保持原有词形）
- head：词典原形（动词原形、名词单数；词组用通用形式，如 "in one's possession"）
- pos：n. / v. / adj. / adv. / phr. v. / idiom / phr. 等
- ipa：head 的美式音标，如 /ˈprɑːsɪkjuːt/
- zh：在此语境下的简明中文释义（不超过 12 个字）

只输出 JSON，不要任何其他文字，不要代码块标记。必须包含下面“字幕行”中的每一个行号：
{{"cues":[{{"i":行号,"zh":"译文","items":[{{"text":"","head":"","pos":"","ipa":"","zh":""}}]}}]}}
{context}
字幕行：
{lines}
"""


# Claude only ever receives the prompt text (title + subtitle lines). It runs with all tools
# disabled and in an empty directory, so it has no way to read videos, audio or any other file.
EMPTY_DIR = tempfile.mkdtemp(prefix="hel-claude-")


def call_claude(prompt, model):
    exe = shutil.which("claude")
    if not exe:
        sys.exit("`claude` CLI not found on PATH (needed for translation and word selection).")
    env = {k: v for k, v in os.environ.items() if k not in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT")}
    r = subprocess.run(
        [exe, "-p", "--model", model, "--output-format", "json", "--system-prompt", SYSTEM,
         "--tools", "",                 # no built-in tools (no file access, no shell, no web)
         "--strict-mcp-config",         # no MCP servers/connectors either (Gmail, Drive, desktop tools...)
         "--no-session-persistence"],   # don't keep a transcript of the request on disk
        input=prompt, capture_output=True, text=True, encoding="utf-8", errors="replace",
        env=env, cwd=EMPTY_DIR, timeout=900)
    if r.returncode != 0:
        raise RuntimeError(f"claude exited {r.returncode}: {(r.stderr or r.stdout).strip()[:400]}")
    result = json.loads(r.stdout)["result"]
    return json.loads(result[result.index("{"): result.rindex("}") + 1])


def annotate_chunk(k, cues, start, title, model, cache_dir):
    cache = cache_dir / f"{k:04d}.json"
    if cache.exists():
        return json.loads(cache.read_text("utf-8"))
    chunk = cues[start:start + CHUNK]
    lines = "\n".join(f"[{start + j}] {' '.join(c['words'])}" for j, c in enumerate(chunk))
    prev = cues[max(0, start - 3):start]
    context = ("\n前文（仅供理解上下文，不要输出）：\n" + "\n".join(" ".join(c["words"]) for c in prev) + "\n") if prev else ""
    prompt = PROMPT.format(title=title, context=context, lines=lines)
    wanted = set(range(start, start + len(chunk)))
    best, err = {}, None
    for _ in range(3):
        try:
            got = {c["i"]: c for c in call_claude(prompt, model)["cues"] if c.get("i") in wanted}
        except Exception as e:
            err = e
            continue
        if len(got) > len(best):
            best = got
        if len(best) == len(wanted):
            break
    if not best:
        raise RuntimeError(f"annotation failed for lines {start}-{start + len(chunk) - 1}: {err}")
    out = [best.get(i, {"i": i, "zh": "", "items": []}) for i in sorted(wanted)]
    cache.write_text(json.dumps(out, ensure_ascii=False), "utf-8")
    return out


def norm(tok):
    return re.sub(r"[^a-z0-9']+", "", tok.lower().replace("’", "'"))


def locate(words, text):
    """Find `text` as a contiguous run of words; return (first_index, last_index) or None."""
    target = [n for n in map(norm, text.split()) if n]
    idx = [(i, n) for i, n in enumerate(map(norm, words)) if n]
    for p in range(len(idx) - len(target) + 1):
        if target and [n for _, n in idx[p:p + len(target)]] == target:
            return idx[p][0], idx[p + len(target) - 1][0]
    return None


def assemble(cues, annotated):
    """Merge LLM output into cues and build the per-video word list."""
    entries, index, dropped = [], {}, 0
    for cue, ann in zip(cues, annotated):
        cue["zh"] = ann.get("zh", "")
        items = []
        for it in ann.get("items") or []:
            span = locate(cue["words"], it.get("text", ""))
            head = (it.get("head") or it.get("text") or "").strip()
            if not span or not head:
                dropped += 1
                continue
            key = head.lower()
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
    return entries, dropped


# ---------------------------------------------------------------- commands

def cmd_add(a):
    src = Path(a.video).expanduser().resolve()
    if not src.is_file():
        sys.exit(f"Not a file: {src}")
    start, length = parse_time(a.start), parse_time(a.duration)
    clip = start is not None or length is not None
    tag = f"{src}|{start}|{length}|{a.srt}|{a.asr}"
    vid = re.sub(r"[^A-Za-z0-9]+", "-", src.stem).strip("-")[:40] + "-" + hashlib.sha1(tag.encode()).hexdigest()[:6]
    out = DATA / vid
    (out / "chunks").mkdir(parents=True, exist_ok=True)
    title = a.title or src.stem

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
    starts = list(range(0, len(cues), CHUNK))
    done = [0]
    lock = threading.Lock()

    def work(k):
        res = annotate_chunk(k, cues, starts[k], title, a.model, out / "chunks")
        with lock:
            done[0] += 1
            print(f"\r  annotating {done[0]}/{len(starts)}", end="", flush=True)
        return res

    with ThreadPoolExecutor(a.jobs) as pool:
        annotated = [c for chunk in pool.map(work, range(len(starts))) for c in chunk]
    print()
    entries, dropped = assemble(cues, annotated)

    # 3. a file the browser can play
    playable = src
    if clip or src.suffix.lower() not in BROWSER_CONTAINERS or audio[track][0] not in BROWSER_AUDIO:
        playable = out / "video.mp4"
        if not playable.exists():
            print("  preparing browser-playable mp4 (video copied, audio -> AAC)...")
            tagv = ["-tag:v", "hvc1"] if vcodec == "hevc" else []
            run_ffmpeg([*seek, "-i", str(src), "-map", "0:v:0", "-map", f"0:a:{track}", "-c:v", "copy", *tagv,
                        "-c:a", "aac", "-b:a", "192k", "-ac", "2", "-movflags", "+faststart", str(playable)])

    data = {"id": vid, "title": title, "source": str(src), "video": str(playable),
            "duration": round(duration, 1), "cues": cues, "entries": entries}
    (out / "data.json").write_text(json.dumps(data, ensure_ascii=False), "utf-8")
    note = f" ({dropped} items dropped: text not found in line)" if dropped else ""
    print(f"  done: {len(entries)} words/phrases{note}\n  watch it:  uv run hel.py serve")


def library():
    items = []
    for f in sorted(DATA.glob("*/data.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        d = json.loads(f.read_text("utf-8"))
        items.append({"id": d["id"], "title": d["title"], "duration": d["duration"],
                      "words": len(d["entries"]), "lines": len(d["cues"])})
    return items


def cmd_list(a):
    for it in library():
        print(f"{it['id']:50} {it['words']:4} words  {it['duration'] / 60:6.1f} min  {it['title']}")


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

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/":
            return self.send_bytes((WEB / "index.html").read_bytes(), "text/html; charset=utf-8")
        if path == "/api/library":
            return self.send_bytes(json.dumps(library(), ensure_ascii=False).encode(), "application/json")
        if m := re.fullmatch(r"/(api/data|video)/([A-Za-z0-9-]+)", path):
            f = DATA / m[2] / "data.json"
            if f.is_file():
                if m[1] == "api/data":
                    return self.send_bytes(f.read_bytes(), "application/json")
                video = Path(json.loads(f.read_text("utf-8"))["video"])
                if video.is_file():
                    return self.send_file(video)
        self.send_bytes(b"not found", "text/plain", 404)


def cmd_serve(a):
    DATA.mkdir(exist_ok=True)
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), Handler)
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
    ad.add_argument("--audio-track", type=int, help="audio track index (default: first English track)")
    ad.add_argument("--model", default="sonnet", help="Claude model for translation/word selection")
    ad.add_argument("--whisper", default="large-v3", help="faster-whisper model")
    ad.add_argument("--jobs", type=int, default=4, help="parallel Claude requests")
    ad.set_defaults(fn=cmd_add)
    sv = sub.add_parser("serve", help="open the player")
    sv.add_argument("--port", type=int, default=8765)
    sv.add_argument("--no-browser", action="store_true")
    sv.set_defaults(fn=cmd_serve)
    sub.add_parser("list", help="list processed videos").set_defaults(fn=cmd_list)
    a = p.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
