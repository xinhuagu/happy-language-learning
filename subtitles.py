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
    regions = {_attr(r, "id"): r for r in root.iter() if _local(r.tag) == "region"}
    rows = {}  # (begin, end) -> the rows on screen for exactly that time: [(height, text)], in file order
    for p in root.iter():
        if _local(p.tag) != "p":
            continue
        try:
            s, e = _seconds(p.attrib["begin"], rate), _seconds(p.attrib["end"], rate)
        except (KeyError, ValueError):
            continue
        text = " ".join(_text(p).split())
        if text:
            rows.setdefault((round(s, 2), round(e, 2)), []).append((_height(p, regions), text))
    cues = []
    for (s, e), group in rows.items():
        # Captions made for television have every row as a <p> of its own, placed by a region, and the
        # rows of one caption are in no particular order in the file: they are one line, read from the top.
        if all(h is not None for h, _ in group):
            group.sort(key=lambda row: row[0])
        cues.append({"s": s, "e": e, "text": " ".join(t for _, t in group)})
    return sorted(cues, key=lambda c: c["s"])


def _attr(el, name):
    return next((v for k, v in el.attrib.items() if _local(k) == name), None)


def _height(p, regions):
    """How far down the screen the text of a <p> is, for putting rows in order; None when the file does not say."""
    region = regions.get(p.attrib.get("region"))
    get = lambda name: _attr(p, name) or (_attr(region, name) if region is not None else None)
    try:
        y = float(re.findall(r"-?[\d.]+", get("origin"))[1])
        if get("displayAlign") == "after":  # the text sits at the bottom of its box
            y += float(re.findall(r"-?[\d.]+", get("extent"))[1])
        return y
    except (TypeError, IndexError, ValueError):
        return None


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
