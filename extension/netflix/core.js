// Netflix mode: the decisions that need neither the page nor the extension APIs, so they can be loaded
// in both worlds of the content script and tested with `node --test extension/netflix/`.
(() => {
  // index of the last element whose key is <= t, or -1
  function lastAtOrBefore(arr, key, t) {
    let lo = 0, hi = arr.length - 1, ans = -1;
    while (lo <= hi) { const mid = (lo + hi) >> 1; if (arr[mid][key] <= t) { ans = mid; lo = mid + 1; } else hi = mid - 1; }
    return ans;
  }

  // Which of the player's subtitle tracks to read: English as written for hearing viewers if there is
  // one (closed captions carry sound descriptions), and Simplified Chinese before Traditional.
  function pickTracks(list) {
    const text = (list || []).filter(t => t && !t.isNoneTrack && !t.isForcedNarrative && !t.isImageBased && t.bcp47);
    const en = text.filter(t => t.bcp47 === "en" || t.bcp47.startsWith("en-"));
    const zh = text.filter(t => t.bcp47.startsWith("zh"));
    return {
      en: en.find(t => t.rawTrackType === "SUBTITLES") || en[0] || null,
      zh: zh.find(t => t.bcp47 === "zh-Hans") || zh.find(t => t.bcp47 === "zh-Hant") || zh[0] || null,
    };
  }

  // A subtitle file the player loaded says its language but not its episode. The one loaded first once
  // this episode appeared is this episode's; anything older belongs to the one before.
  function chooseCapture(captures, lang, seenAt) {
    return captures.find(c => c.lang === lang && c.at >= seenAt - 10000) || null;
  }

  function latestCapture(captures, lang, after) {
    return captures.filter(c => c.lang === lang && c.at > after).pop() || null;
  }

  // The track to put back after reading another one: what the viewer had chosen, "off" included.
  function restoreTarget(record, list) {
    if (!record) return null;
    if (record.none) return list.find(t => t.isNoneTrack) || null;
    const same = list.filter(t => !t.isNoneTrack && t.bcp47 === record.bcp47);
    return same.find(t => t.rawTrackType === record.rawTrackType) || same[0] || null;
  }

  // the line on screen at time t: it stays a moment after its end, as in the player page
  function cueAt(cues, t) {
    const ci = lastAtOrBefore(cues, "s", t);
    return ci >= 0 && t > cues[ci].e + 0.8 ? -1 : ci;
  }

  // lines to have annotated: from the one on screen to `ahead` seconds later
  function wantRange(cues, t, ahead = 600) {
    const start = cues.findIndex(c => c.e >= t);
    if (start < 0) return [0, 0];
    return [start, Math.max(start, lastAtOrBefore(cues, "s", t + ahead) + 1)];
  }

  // where "previous line" / "next line" goes, in seconds
  function jumpTarget(cues, t, dir) {
    const ci = lastAtOrBefore(cues, "s", t);
    let target = dir > 0 ? ci + 1 : (ci >= 0 && t - cues[ci].s > 1.5 ? ci : ci - 1);
    target = Math.max(0, Math.min(cues.length - 1, target));
    return cues[target].s;
  }

  // Chinese for a line: its own translation once there is one, Netflix's subtitle until then
  function zhFor(cue, line) {
    return line && line.zh ? line.zh : cue.nz;
  }

  function mergeLines(lines, incoming) {
    for (const rec of incoming || []) lines[rec.i] = rec;
    return !!(incoming && incoming.length);
  }

  // Word list for the lines annotated so far, in the shape the player page uses: entries in order of
  // first appearance, and every highlighted occurrence (`hits`) in time order.
  function buildIndex(cues, lines) {
    const found = [];
    for (const i of Object.keys(lines)) {
      const cue = cues[i];
      if (!cue) continue;
      for (const it of lines[i].items || []) found.push({ t: cue.wt[it.a] ?? cue.s, c: Number(i), it });
    }
    found.sort((x, y) => x.t - y.t || x.c - y.c);
    const entries = [], index = new Map(), hits = [];
    for (const { t, c, it } of found) {
      const key = it.head.toLowerCase();
      if (!index.has(key)) {
        index.set(key, entries.length);
        entries.push({ head: it.head, pos: it.pos, ipa: it.ipa, zh: it.zh, count: 0 });
      }
      const e = index.get(key);
      hits.push({ t, e, n: entries[e].count++, c, zh: it.zh, seen: 0 });
    }
    const occ = entries.map(() => []);
    let seen = -1;
    for (const h of hits) { seen = Math.max(seen, h.e); h.seen = seen; occ[h.e].push(h); }
    return { entries, hits, occ };
  }

  // where clicking a word goes: its next example after t, or back to the first
  function nextOccurrence(hitsOfEntry, cues, t) {
    return hitsOfEntry.find(h => cues[h.c].s > t + 0.05) || hitsOfEntry[0];
  }

  // "," and "." mark the word that is lit in the list (worth learning / too easy): two keys side by
  // side, unshifted, in the same place on a German keyboard as on a US one
  const KEYS = { r: "replay", a: "prev", d: "next", c: "zh", l: "panel", h: "toggle", ",": "up", ".": "down" };

  // What a key press means here, or null to leave it to Netflix: its own shortcuts (space, arrows, F,
  // M, S) are not in the table, and nothing is taken while the viewer types or holds a modifier.
  function handlesKey(e) {
    if (e.ctrlKey || e.altKey || e.metaKey || typeof e.key !== "string") return null;
    const el = e.target || {};
    if (el.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName)) return null;
    return KEYS[e.key.toLowerCase()] || null;
  }

  // The viewer's mark on a word after clicking `clicked` ("up": worth learning, "down": too easy):
  // clicking the mark that is already set takes it back.
  function toggleVote(current, clicked) {
    return current === clicked ? null : clicked;
  }

  // What is playing, for the translator: "show - episode", or the film's title. `video` is Netflix's
  // description of a title (not a public format: anything may be missing, and then less is said).
  function titleOf(video, movieId) {
    if (!video || typeof video.title !== "string") return "";
    const seasons = Array.isArray(video.seasons) ? video.seasons : [];
    const ep = seasons.flatMap(s => (s && Array.isArray(s.episodes) ? s.episodes : [])).find(e => e && String(e.id) === String(movieId));
    return ep && typeof ep.title === "string" && ep.title && ep.title !== video.title ? `${video.title} - ${ep.title}` : video.title;
  }

  const HELCore = { titleOf, lastAtOrBefore, pickTracks, chooseCapture, latestCapture, restoreTarget, cueAt, wantRange, jumpTarget,
                    zhFor, mergeLines, buildIndex, nextOccurrence, handlesKey, toggleVote };
  globalThis.HELCore = HELCore;
  if (typeof module !== "undefined") module.exports = HELCore;
})();
