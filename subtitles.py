"""Subtitle files: TTML (the format streaming sites such as Netflix serve) read into timed lines, and the
Chinese line shown while a line has no translation of its own.
"""
import bisect
import re
import xml.etree.ElementTree as ET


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
    """Subtitle lines of a TTML file: [{"s": seconds, "e": seconds, "text": str}], in time order."""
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
