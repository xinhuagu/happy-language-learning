"""Netflix mode: subtitles read from the Netflix player by the browser extension are translated and
annotated here, line by line, while the episode plays. The video itself never leaves Netflix.
"""
import re
import xml.etree.ElementTree as ET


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
    out = []
    for c in en:
        best, text = 0.0, ""
        for z in zh:
            overlap = min(c["e"], z["e"]) - max(c["s"], z["s"])
            if overlap > best:
                best, text = overlap, z["text"]
        out.append(text)
    return out
