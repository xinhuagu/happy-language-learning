// The decisions of the learning layer that need neither the page nor the extension APIs, so they can be
// tested with `node --test extension/learn/core.test.js`.
(() => {
  // index of the last element whose key is <= t, or -1
  function lastAtOrBefore(arr, key, t) {
    let lo = 0, hi = arr.length - 1, ans = -1;
    while (lo <= hi) { const mid = (lo + hi) >> 1; if (arr[mid][key] <= t) { ans = mid; lo = mid + 1; } else hi = mid - 1; }
    return ans;
  }

  // the line on screen at time t: it stays a moment after its end, as in the player page
  function cueAt(cues, t) {
    const ci = lastAtOrBefore(cues, "s", t);
    return ci >= 0 && t > cues[ci].e + 0.8 ? -1 : ci;
  }

  // Some sites run the video clock ahead of the subtitles by `shift` seconds (video time = subtitle time + shift).
  // contentTime is the playhead in subtitle time, videoTime the inverse; no shift means the two are the same.
  function contentTime(videoSeconds, shift) {
    return videoSeconds - (shift || 0);
  }

  function videoTime(contentSeconds, shift) {
    return contentSeconds + (shift || 0);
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

  // Chinese for a line: its own translation once there is one, the site's own subtitle until then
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
      const key = wordKey(it.head);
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

  // What a key press means here, or null to leave it to the site: its own shortcuts (space, arrows, F,
  // M, S and the like) are not in the table, and nothing is taken while the viewer types or holds a modifier.
  function handlesKey(e) {
    if (e.ctrlKey || e.altKey || e.metaKey || typeof e.key !== "string") return null;
    const el = e.target || {};
    if (el.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName)) return null;
    return KEYS[e.key.toLowerCase()] || null;
  }

  // The viewer's mark on a word after clicking `clicked` ("up": worth learning, "down": too easy):
  // clicking the mark that is already set takes it back.
  // the one definition of which words are the same word: marks are kept under this key
  function wordKey(head) {
    return String(head).trim().toLowerCase();
  }

  function toggleVote(current, clicked) {
    return current === clicked ? null : clicked;
  }

  const HELCore = { contentTime, videoTime, lastAtOrBefore, cueAt, wantRange, jumpTarget,
                    zhFor, mergeLines, buildIndex, nextOccurrence, handlesKey, toggleVote, wordKey };
  globalThis.HELCore = HELCore;
  if (typeof module !== "undefined") module.exports = HELCore;
})();
