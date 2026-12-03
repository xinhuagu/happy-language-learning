"""Translation and word selection: the prompt and the call to the Claude Code CLI.

Used by stream.py for the lines of the video being watched.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

SYSTEM = ("You are an expert English teacher for Chinese-speaking learners and a professional "
          "English-to-Chinese subtitle translator. You reply with a single JSON object and nothing else.")

# where the English lines came from; goes into the first line of the prompt
ASR_NOTE = "语音识别所得，个别词可能识别有误，请按上下文理解"
OFFICIAL_NOTE = "官方字幕"

PROMPT = """视频：《{title}》。下面是按时间顺序的英文字幕行（{note}）。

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
{{"cues":[{{"i":行号,"zh":"译文","items":[{{"text":"","head":"","pos":"","ipa":"","zh":""}}]}}]}}
{context}
字幕行：
{lines}
{reference}"""

# Claude only ever receives the prompt text (title + subtitle lines). It runs with all tools
# disabled and in an empty directory, so it has no way to read videos, audio or any other file.
EMPTY_DIR = tempfile.mkdtemp(prefix="hel-claude-")


class Declined(Exception):
    """Claude answered in prose instead of JSON: it would not work on that passage."""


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
    if "{" not in result:
        raise Declined(result.strip()[:200])
    return json.loads(result[result.index("{"): result.rindex("}") + 1])


_PLACEHOLDER = re.compile(r"\s*[（(\[【][^）)\]】]*(?:未|无法|不予|不便)[^）)\]】]{0,4}翻译[^）)\]】]*[）)\]】]\s*")


def is_placeholder(zh):
    """True for a note standing where a translation should be, such as "（此行未翻译）": the whole
    text is one bracketed remark saying the line was not translated."""
    return isinstance(zh, str) and bool(_PLACEHOLDER.fullmatch(zh))


def build_prompt(title, cues, start, count, reference="", note=ASR_NOTE, level=""):
    """The request for `count` lines from `start`. `reference` is a ready-made block appended after the
    lines (a second transcript, an official translation...), or empty. `level` is a ready-made block on
    its own lines (learning.level_note) placed above the lines, or empty."""
    chunk = cues[start:start + count]
    lines = "\n".join(f"[{start + j}] {' '.join(c['words'])}" for j, c in enumerate(chunk))
    prev = cues[max(0, start - 3):start]
    context = ("\n前文（仅供理解上下文，不要输出）：\n" + "\n".join(" ".join(c["words"]) for c in prev) + "\n") if prev else ""
    return PROMPT.format(title=title, note=note, context=context + ("\n" + level if level else ""), lines=lines, reference=reference)


def annotate_lines(cues, start, count, title, model, reference="", note=ASR_NOTE, level=""):
    """One request for `count` lines from `start` -> {line number: annotation}."""
    prompt = build_prompt(title, cues, start, count, reference, note, level)
    wanted = set(range(start, start + len(cues[start:start + count])))
    best, err, refusals = {}, None, 0
    for _ in range(3):
        try:
            got = {c["i"]: c for c in call_claude(prompt, model)["cues"] if c.get("i") in wanted}
        except Declined as e:
            err, refusals = e, refusals + 1
            if refusals == 2:  # a refusal is about the content; asking a third time will not change it
                break
            continue
        except Exception as e:
            err = e
            continue
        # Now and then a reply holds "（此行未翻译）" where translations should be. The same request
        # asked again nearly always comes back translated, so such lines count as not answered.
        # A line left empty is not answered either: usually two lines shown together were translated
        # into the first of them.
        skipped = sorted(i for i, c in got.items() if is_placeholder(c.get("zh")) or not str(c.get("zh") or "").strip())
        if not skipped and len(got) == len(wanted):
            return got  # a reply that is whole is better than one put together from pieces
        if any(is_placeholder(got[i].get("zh")) for i in skipped):
            err = Declined(f"lines {skipped[0]}-{skipped[-1]} came back as placeholders")
        for i, c in got.items():
            if i not in skipped:
                best.setdefault(i, c)
        if len(best) == len(wanted):
            break
    if not best:
        if isinstance(err, Declined):
            raise err
        raise RuntimeError(f"annotation failed for lines {start}-{start + len(wanted) - 1}: {err}")
    return best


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


def locate_across(first, second, text):
    """Find `text` as a run of words that begins in the line `first` and ends in the next line, `second`;
    return (its first index in `first`, its last index in `second`) or None."""
    target = [n for n in map(norm, text.split()) if n]
    head = [i for i, n in enumerate(map(norm, first)) if n]
    tail = [i for i, n in enumerate(map(norm, second)) if n]
    said = [norm(first[i]) for i in head] + [norm(second[i]) for i in tail]
    for p in range(max(0, len(head) - len(target) + 1), len(head)):
        if said[p:p + len(target)] == target:
            return head[p], tail[p + len(target) - 1 - len(head)]
    return None
