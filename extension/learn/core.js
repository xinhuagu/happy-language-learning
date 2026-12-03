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

  // The video's timeline on some sites is more than the programme: `lead` seconds come before it, and at the
  // programme times in `breaks` an interruption may be spliced into the same video while it plays (the
  // video's duration grows by its length). `length` is the video's duration with nothing spliced in. The
  // subtitles count programme time. Without a description (null) video time and programme time are the same.
  // `spliced` is what has been found so far for one title: { <index of break>: seconds }.

  // the description cleaned, or null when it is not one that can be used
  function timeline(desc) {
    if (desc === null || typeof desc !== "object" || !Array.isArray(desc.breaks)) return null;
    const { lead, length } = desc;
    if (!Number.isFinite(lead) || lead < 0 || !Number.isFinite(length) || length <= 0) return null;
    if (!desc.breaks.every(b => Number.isFinite(b) && b > 0)) return null;
    return { lead, breaks: [...desc.breaks].sort((a, b) => a - b), length };
  }

  // Whether a spliced state recorded against the breaks `a` still holds for the breaks `b`: it is keyed by
  // the index of a break, so only when the lists are the same (a later reply for the same title can list
  // fewer, the ones already passed left out). Both are lists of a cleaned timeline (null: no timeline, none).
  function sameBreaks(a, b) {
    const list = x => (x === null ? [] : x);
    a = list(a); b = list(b);
    return Array.isArray(a) && Array.isArray(b) && a.length === b.length && a.every((x, i) => x === b[i]);
  }

  // the usable entries of a spliced state, as an array by break (0 where there is none)
  function splicedList(desc, spliced) {
    const s = spliced !== null && typeof spliced === "object" ? spliced : {};
    return desc.breaks.map((_, i) => (Number.isFinite(s[i]) && s[i] > 0 ? s[i] : 0));
  }

  // The state after looking at the video's duration: when it is longer than everything known explains,
  // the excess is an interruption that has been spliced in. It is spliced in shortly before the playhead
  // gets to its break, or when the playhead is taken across it, or it was passed while nobody looked (the
  // mode was off): so it belongs to the latest break without one that the playhead has reached or nearly
  // reached (its place in the video at most REACH seconds ahead); when the playhead is before every such
  // break, to the nearest. A duration that shrank means the player built its timeline afresh. Differences
  // under NOISE seconds are neither (a video can be a little longer than its title; interruptions are far longer).
  // The state given is never changed; when nothing is new it is the one returned.
  const NOISE = 5, REACH = 60;
  function noteDuration(desc, spliced, duration, videoSeconds) {
    const d = timeline(desc);
    if (!d || !Number.isFinite(duration)) return spliced;
    const list = splicedList(d, spliced);
    const sum = list.reduce((a, b) => a + b, 0);
    const excess = duration - d.length - sum;
    if (excess < -NOISE) return list.some(x => x > 0) ? {} : spliced;
    if (excess < NOISE || !Number.isFinite(videoSeconds)) return spliced;
    let latest = -1, nearest = -1, bestGap = Infinity, before = 0;
    d.breaks.forEach((b, i) => {
      const at = d.lead + b + before;
      if (!list[i]) {
        if (at <= videoSeconds + REACH) latest = i;
        if (Math.abs(at - videoSeconds) < bestGap) { nearest = i; bestGap = Math.abs(at - videoSeconds); }
      }
      before += list[i];
    });
    const best = latest >= 0 ? latest : nearest;
    if (best < 0) return spliced;
    const out = {};
    list.forEach((x, i) => { if (x) out[i] = x; });
    out[best] = excess;
    return out;
  }

  // The playhead in programme time for a video time, or null while an interruption plays. Before the lead
  // is over it is negative.
  function contentTime(desc, spliced, videoSeconds) {
    const d = timeline(desc);
    if (!d) return videoSeconds;
    if (!Number.isFinite(videoSeconds)) return null;
    const list = splicedList(d, spliced);
    let before = 0;
    for (let i = 0; i < d.breaks.length; i++) {
      if (!list[i]) continue;
      const at = d.lead + d.breaks[i] + before;
      if (videoSeconds < at) break;
      if (videoSeconds < at + list[i]) return null;
      before += list[i];
    }
    return videoSeconds - d.lead - before;
  }

  // the video time of a programme time: the inverse of contentTime
  function videoTime(desc, spliced, contentSeconds) {
    const d = timeline(desc);
    if (!d) return contentSeconds;
    const list = splicedList(d, spliced);
    let before = 0;
    d.breaks.forEach((b, i) => { if (b <= contentSeconds) before += list[i]; });
    return d.lead + contentSeconds + before;
  }

  // Whether two programme times have no break between them: stretch i runs from breaks[i-1] (included)
  // to breaks[i]. Moving the playhead is only safe inside one stretch.
  function sameStretch(desc, a, b) {
    const d = timeline(desc);
    if (!d) return true;
    if (!Number.isFinite(a) || !Number.isFinite(b)) return false;
    const stretch = t => d.breaks.filter(x => x <= t).length;
    return stretch(a) === stretch(b);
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

  // The words to show for a line: in ordinary case once the server has them so (the site's are all
  // capitals for some titles), the site's own until then. Word for word the same, so items fit both.
  // `rough` is the line from plainCase, shown for a line in capitals that the server has not got to yet.
  function wordsFor(cue, line, rough) {
    if (line && Array.isArray(line.en) && line.en.length === cue.words.length) return line.en;
    return Array.isArray(rough) && rough.length === cue.words.length ? rough : cue.words;
  }

  // a line written all in capitals: nothing in lower case, and a word long enough to tell (as on the server)
  function shouted(words) {
    const text = words.join(" ");
    return text === text.toUpperCase() && /[A-Z]{3}/.test(text);
  }

  // For a subtitle file written in capitals (more of its lines are than have a lower-case letter), each
  // such line in lower case with a capital at the start of a sentence and for "I": what can be done at
  // once, without knowing which words are names. By line; nothing for a line that is not in capitals,
  // and null for a file that is not.
  function plainCase(cues) {
    const lower = cues.filter(c => /[a-z]/.test(c.words.join(" "))).length;
    if (cues.filter(c => shouted(c.words)).length <= lower) return null;
    // in such a file a short line ("AH!", "NO.") is in capitals for the same reason
    const loud = cues.map(c => { const text = c.words.join(" "); return text === text.toUpperCase() && /[A-Z]/.test(text); });
    let start = true;   // the next word begins a sentence
    return cues.map((c, i) => {
      if (!loud[i]) { start = true; return undefined; }   // a sound description: what follows starts afresh
      const out = c.words.map(w => {
        let v = loud[i] ? w.toLowerCase() : w;
        if (loud[i]) {
          v = v.replace(/(^|[^a-z'’])i(?=$|[^a-z])/g, "$1I");   // I, I'm, I'll
          v = v.replace(/(^|[^a-z])(ok|tv)(?=$|[^a-z])/g, (m, pre, word) => pre + word.toUpperCase());
          if (start) v = v.replace(/[A-Za-z]/, ch => ch.toUpperCase());
        }
        if (/[A-Za-z0-9]/.test(w)) start = /[.?!]["'”’)\]]*$/.test(w);
        return v;
      });
      return loud[i] ? out : undefined;
    });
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
      // `cont`: the rest of a phrase that began in the line before, where it is counted
      for (const it of lines[i].items || []) if (!it.cont) found.push({ t: cue.wt[it.a] ?? cue.s, c: Number(i), it });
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

  const HELCore = { timeline, sameBreaks, noteDuration, contentTime, videoTime, sameStretch, lastAtOrBefore, cueAt, wantRange, jumpTarget,
                    zhFor, wordsFor, plainCase, mergeLines, buildIndex, nextOccurrence, handlesKey, toggleVote, wordKey };
  globalThis.HELCore = HELCore;
  if (typeof module !== "undefined") module.exports = HELCore;
})();
