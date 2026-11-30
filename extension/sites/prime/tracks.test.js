// node --test extension/sites/prime/tracks.test.js
const test = require("node:test");
const assert = require("node:assert/strict");
const P = require("./tracks.js");

const sub = (languageCode, type, extra = {}) => ({ languageCode, type, url: `https://cf-timedtext.example/${languageCode}-${type}.ttml2`, ...extra });

test("pickSubtitles prefers plain subtitles over SDH, en-us among English, zh-hans among Chinese", () => {
  const sdh = sub("en-us", "Sdh"), de = sub("de-de", "Subtitle"), hans = sub("zh-hans", "Subtitle"), hant = sub("zh-hant", "Subtitle");
  const p = P.pickSubtitles([sdh, de, hans, hant]);
  assert.equal(p.en, sdh);
  assert.equal(p.zh, hans);
  const gb = sub("en-gb", "Subtitle");
  assert.equal(P.pickSubtitles([sdh, gb, hans]).en, gb);
  const us = sub("en-us", "Subtitle");
  assert.equal(P.pickSubtitles([gb, us]).en, us);
  assert.equal(P.pickSubtitles([de, hant]).en, null);
  assert.equal(P.pickSubtitles([de, hant]).zh, hant);
  assert.equal(P.pickSubtitles([de, sub("zh-tw", "Subtitle")]).zh.languageCode, "zh-tw");
  assert.equal(P.pickSubtitles([sub("EN-US", "SUBTITLE")]).en.languageCode, "EN-US");
});

test("pickSubtitles ignores entries without a url and survives junk", () => {
  assert.deepEqual(P.pickSubtitles([{ languageCode: "en-us", type: "Subtitle" }, { languageCode: "zh-hans", url: 5 }]), { en: null, zh: null });
  assert.deepEqual(P.pickSubtitles([null, "x", 3, {}]), { en: null, zh: null });
  for (const j of [null, undefined, "x", 5, {}]) assert.deepEqual(P.pickSubtitles(j), { en: null, zh: null });
});

test("shiftSeconds sums what plays before the first Main item", () => {
  const card = { type: "Card", startMs: 0, endMs: 6006 };
  assert.equal(P.shiftSeconds([card, { type: "Main", startMs: 0, endMs: 804637 }, { type: "Remote" }, { type: "Main", startMs: 804637, endMs: 1881421 }]), 6.006);
  assert.equal(P.shiftSeconds([{ type: "Main", startMs: 0, endMs: 97000 }]), 0);
  assert.equal(P.shiftSeconds([card, { type: "Card", startMs: 6006, endMs: 10006 }, { type: "Main", startMs: 0, endMs: 5 }]), 10.006);
  assert.equal(P.shiftSeconds([card, { type: "Remote" }, { type: "Main", startMs: 0, endMs: 5 }]), 6.006);
  assert.equal(P.shiftSeconds([card]), 0);
  // an item that ends before it starts is ignored: the lead is never negative
  assert.equal(P.shiftSeconds([{ type: "Card", startMs: 6006, endMs: 0 }, { type: "Main", startMs: 0, endMs: 5 }]), 0);
  assert.equal(P.shiftSeconds([card, { type: "Card", startMs: 9000, endMs: 1000 }, { type: "Main", startMs: 0, endMs: 5 }]), 6.006);
  for (const j of [null, undefined, "x", {}, [null, "x"]]) assert.equal(P.shiftSeconds(j), 0);
});

// the play order measured on the real player: a logo card, then the programme in four parts with an ad break between each
const measured = [{ type: "Card", startMs: 0, endMs: 6006 }, { type: "Main", startMs: 0, endMs: 804637 }, { type: "Remote" },
  { type: "Main", startMs: 804637, endMs: 1881421 }, { type: "Remote" }, { type: "Main", startMs: 1881421, endMs: 2917456 }, { type: "Remote" },
  { type: "Main", startMs: 2917456, endMs: 3750000 }];

test("timeline: the lead before the programme, the breaks between its Main parts, the length", () => {
  assert.deepEqual(P.timeline(measured, 3756006), { lead: 6.006, breaks: [804.637, 1881.421, 2917.456], length: 3756.006 });
  assert.deepEqual(P.timeline([{ type: "Main", startMs: 0, endMs: 97000 }], 97000), { lead: 0, breaks: [], length: 97 });
  assert.deepEqual(P.timeline(undefined, 1000), { lead: 0, breaks: [], length: 1 });
  // a Main part without a usable start: it starts where the Main part before it ends
  const gap = [measured[0], measured[1], { type: "Remote" }, { type: "Main", endMs: 1881421 }, { type: "Remote" }, measured[5]];
  assert.deepEqual(P.timeline(gap, 3756006), { lead: 6.006, breaks: [804.637, 1881.421], length: 3756.006 });
  // neither usable: a break would be missing, so there is no timeline (and summarize finds the title unusable)
  const lost = [measured[0], { type: "Main", startMs: 0, endMs: "x" }, { type: "Remote" }, { type: "Main", startMs: 0 }];
  assert.equal(P.timeline(lost, 3756006), null);
  assert.equal(P.summarize({ vodPlaylistedPlaybackUrls: { result: { playbackUrls: { fullTitleDurationMs: 3756006, intraTitlePlaylist: lost } } } }), null);
  for (const j of [NaN, 0, -5, "x", undefined]) assert.equal(P.timeline(measured, j), null);
  // a card that ends before it starts adds nothing to the lead (never a negative lead)
  assert.deepEqual(P.timeline([{ type: "Card", startMs: 6006, endMs: 0 }, ...measured.slice(1)], 3750000),
    { lead: 0, breaks: [804.637, 1881.421, 2917.456], length: 3750 });
});

test("summarize reads duration, subtitles and timeline from a reply", () => {
  const trailer = { timedTextUrls: { error: { code: "Invalid", message: "Invalid request" } },
    vodPlaylistedPlaybackUrls: { result: { playbackUrls: { fullTitleDurationMs: 97000, intraTitlePlaylist: [{ type: "Main", startMs: 0, endMs: 97000 }] } } } };
  assert.deepEqual(P.summarize(trailer), { durationMs: 97000, subtitles: [], timeline: { lead: 0, breaks: [], length: 97 } });
  const list = [sub("en-us", "Sdh")];
  const full = { timedTextUrls: { result: { subtitleUrls: list } },
    vodPlaylistedPlaybackUrls: { result: { playbackUrls: { fullTitleDurationMs: 3756006, intraTitlePlaylist: measured } } } };
  assert.deepEqual(P.summarize(full), { durationMs: 3756006, subtitles: list, timeline: { lead: 6.006, breaks: [804.637, 1881.421, 2917.456], length: 3756.006 } });
  const flat = { timedTextUrls: { subtitleUrls: list }, vodPlaylistedPlaybackUrls: { result: { playbackUrls: { fullTitleDurationMs: 1000 } } } };
  assert.deepEqual(P.summarize(flat), { durationMs: 1000, subtitles: list, timeline: { lead: 0, breaks: [], length: 1 } });
  for (const j of [null, "x", {}, undefined, 5]) assert.equal(P.summarize(j), null);
});

test("currentTitle picks the reply whose duration fits the video: episode and trailer in either order, the latest when several fit", () => {
  const trailer = { titleId: "a", durationMs: 97000 }, film = { titleId: "b", durationMs: 3756006 };
  assert.equal(P.currentTitle(null, [trailer, film], 3756, false), "b");
  assert.equal(P.currentTitle(null, [film, trailer], 3756, false), "b");
  assert.equal(P.currentTitle(null, [trailer, film], 97, false), "a");
  const film2 = { titleId: "c", durationMs: 3756500 };
  assert.equal(P.currentTitle(null, [film, film2], 3756, false), "c");
  assert.equal(P.currentTitle(null, [trailer], 3756, false), null);
  assert.equal(P.currentTitle(null, [film, null, "x", { titleId: "d" }], 0, false), null);
  assert.equal(P.currentTitle(null, [film, null, "x", { titleId: "d" }], 3756, false), "b");
});

test("titleId takes only a safe titleId parameter", () => {
  const base = "https://atv-ps-eu.amazon.de/playback/prs/GetVodPlaybackResources?deviceID=x";
  assert.equal(P.titleId(`${base}&titleId=amzn1.dv.gti.0e966bc5-aa69-4ee8-a6e1-ee97f3c1dc5c&a=b`), "amzn1.dv.gti.0e966bc5-aa69-4ee8-a6e1-ee97f3c1dc5c");
  assert.equal(P.titleId(base), null);
  assert.equal(P.titleId(`${base}&titleId=../x`), null);
  assert.equal(P.titleId("/playback/prs/Get?titleId=abc"), "abc");
  for (const j of [null, undefined, 5, {}, "http://"]) assert.equal(P.titleId(j), null);
});

test("titleFromDocument strips Prime Video's decoration", () => {
  assert.equal(P.titleFromDocument("Watch Blade Runner 2099 - Staffel 1 | Prime Video"), "Blade Runner 2099 - Staffel 1");
  assert.equal(P.titleFromDocument("Prime Video"), "Prime Video");
  assert.equal(P.titleFromDocument("Some Film"), "Some Film");
  for (const j of [null, undefined, 5, {}]) assert.equal(P.titleFromDocument(j), "");
});

const rep = (titleId, ms) => ({ titleId, durationMs: ms });

test("currentTitle keeps the title while the same video plays, even when a same-length reply arrives", () => {
  const a = rep("A", 3756006), b = rep("B", 3756500);
  assert.equal(P.currentTitle(null, [a], 3756.006, false), "A");
  assert.equal(P.currentTitle("A", [a, b], 3756.006, true), "A");
  assert.equal(P.currentTitle(null, [a, b], 3756.006, true), "B");   // nothing to keep: the newest
});

test("currentTitle keeps the title while the video grows (an interruption spliced in), not when it shrinks or changes", () => {
  const a = rep("A", 3756006), b = rep("B", 3870000);
  assert.equal(P.currentTitle("A", [a], 3870.12, true), "A");
  assert.equal(P.currentTitle("A", [a, b], 3870.12, true), "B");      // a newer reply fits the grown length: a new title
  assert.equal(P.currentTitle("A", [b, a], 3870.12, true), "A");      // an older one does not count
  assert.equal(P.currentTitle("A", [a, rep("C", 2000000)], 3870.12, true), "A");   // a newer reply that does not fit
  assert.equal(P.currentTitle("A", [a], 3754.6, true), "A");          // within 1.5 s below
  assert.equal(P.currentTitle("A", [a, rep("C", 3000000)], 3000, true), "C");   // more than 1.5 s below: picked afresh
  assert.equal(P.currentTitle("A", [a], 3000, true), null);
  assert.equal(P.currentTitle("A", [a, b], 3870.12, false), "B");     // another <video>: picked afresh
  assert.equal(P.currentTitle("A", [a], 3870.12, false), null);
});

test("currentTitle: the next episode autoplays in the same <video>, longer than the last one", () => {
  const a = rep("A", 3756006), b = rep("B", 4012345);
  assert.equal(P.currentTitle("A", [a, b], 3756.006, true), "A");    // its reply came early (prefetch): A still plays
  assert.equal(P.currentTitle("A", [a, b], 4012.345, true), "B");    // the video now has B's length
  assert.equal(P.currentTitle("B", [a, b], 4012.345 + 114.114, true), "B");   // then an ad in B
});

test("titleReply: the newest reply of the title that the video's length does not rule out", () => {
  const a1 = rep("A", 3756006), a2 = rep("A", 3756006), b = rep("B", 3870000);
  assert.equal(P.titleReply([a1, b, a2], "A", 3870.12), a2);
  assert.equal(P.titleReply([a1, b], "A", 3756.006), a1);
  assert.equal(P.titleReply([a1, b], "A", 3000), null);
  assert.equal(P.titleReply([a1, b], "C", 3756.006), null);
  assert.equal(P.titleReply(null, "A", 10), null);
  assert.equal(P.titleReply([a1, null, "x"], "A", NaN), null);
});

test("currentTitle takes the newest match when the video changes or the old title drops out", () => {
  const a = rep("A", 3756006), b = rep("B", 3756500), c = rep("C", 1000000);
  assert.equal(P.currentTitle("A", [a, b], 3756.006, false), "B");   // another video or duration
  assert.equal(P.currentTitle("A", [b, c], 3756.006, true), "B");    // A no longer among the matches
  assert.equal(P.currentTitle("A", [c], 3756.006, true), null);
  for (const v of [NaN, 0, -1, null]) assert.equal(P.currentTitle("A", [a], v, true), null);
  assert.equal(P.currentTitle("A", null, 10, true), null);
});

test("currentTitle: a new source in the same <video> is a new title, named only by a newer reply", () => {
  const a = rep("A", 3756006);
  // the same source, grown by an ad, no newer reply fits: still A
  assert.equal(P.currentTitle("A", [a], 3870.12, true, null), "A");
  // the source changed and B's reply (longer) came after A's: B
  const longer = rep("B", 4012345);
  assert.equal(P.currentTitle(null, [a, longer], 4012.345, false, a), "B");
  // the source changed, B as long as A (within 1.5 s): A's reply fits too, but B's is the newer one
  const same = rep("B", 3756500);
  assert.equal(P.currentTitle(null, [a, same], 3756.006, false, a), "B");
  assert.equal(P.currentTitle(null, [a, same, rep("C", 3756006)], 3756.006, false, a), "C");   // several newer: the newest
  // the source changed and no newer reply fits (yet): nothing, not A again
  assert.equal(P.currentTitle(null, [a], 3756.006, false, a), null);
  assert.equal(P.currentTitle(null, [same, a], 3756.006, false, a), null);   // B's reply came before A's
  assert.equal(P.currentTitle(null, [a, rep("C", 2000000)], 3756.006, false, a), null);
  // A's reply has dropped out of the remembered ones: every one left is newer
  assert.equal(P.currentTitle(null, [same], 3756.006, false, a), "B");
  // a prefetched reply of the same length while the same source plays on: no switch
  assert.equal(P.currentTitle("A", [a, same], 3756.006, true, null), "A");
});

test("sameSource: the same element, source address and number of loads", () => {
  const v = {}, w = {};
  const kept = { video: v, src: "blob:https://www.amazon.de/1", loads: 1, id: "A" };
  assert.equal(P.sameSource(kept, { video: v, src: "blob:https://www.amazon.de/1", loads: 1 }), true);
  assert.equal(P.sameSource(kept, { video: v, src: "blob:https://www.amazon.de/2", loads: 1 }), false);   // a new source
  assert.equal(P.sameSource(kept, { video: v, src: "blob:https://www.amazon.de/1", loads: 3 }), false);   // reloaded
  assert.equal(P.sameSource(kept, { video: w, src: "blob:https://www.amazon.de/1", loads: 1 }), false);   // another element
  for (const j of [null, undefined, "x"]) {
    assert.equal(P.sameSource(j, kept), false);
    assert.equal(P.sameSource(kept, j), false);
  }
});

// one poll of HELPrime.follow: the element `el` with source `src` (loads 0), duration d (null: not usable)
const el = {}, other = {};
const looking = (d, { src = "s1", player = "open", attached = true, video = el, loads = 0 } = {}) => ({
  player,
  video: d === null ? null : { video, src, loads, duration: d },
  kept: { src, loads, attached },
});
const run = (state, looks, seen) => {
  const ids = [];
  for (const l of looks) { const o = P.follow(state, l, seen); state = o.state; ids.push(o.id); }
  return { state, ids };
};

test("follow: a moment without a usable player on the same source keeps the title", () => {
  const a = rep("A", 3756006), b = rep("B", 3756500);
  // A picked; then one poll without a duration and one without the class, then back: A all along, also
  // with B's same-length reply prefetched meanwhile
  for (const seen of [[a], [a, b]]) {
    let r = run(null, [looking(3756.006)], [a]);
    r = run(r.state, [looking(null), looking(null, { player: "closed" }), looking(3756.006)], seen);
    assert.deepEqual(r.ids, ["A", "A", "A"]);
  }
  // six polls without a duration: null on the sixth, A again as soon as the same source is usable
  let r = run(null, [looking(3756.006)], [a]);
  r = run(r.state, [1, 2, 3, 4, 5, 6].map(() => looking(null)), [a, b]);
  assert.deepEqual(r.ids, ["A", "A", "A", "A", "A", null]);
  assert.deepEqual(run(r.state, [looking(3756.006)], [a, b]).ids, ["A"]);
  assert.equal(P.follow(r.state, looking(3756.006), [a, b]).reply, a);
});

test("follow: a closed player lets the title go; only a reply fetched after the close names it again", () => {
  const a = rep("A", 3756006), b = rep("B", 3756500), a2 = rep("A", 3756006);
  // closed (the class gone) for six polls, then reopened on the same source, B's reply seen before the close
  let r = run(null, [looking(3756.006)], [a, b]);
  r = run(r.state, [1, 2, 3, 4, 5, 6].map(() => looking(null, { player: "closed" })), [a, b]);
  assert.equal(r.ids[5], null);
  assert.deepEqual(run(r.state, [looking(3756.006)], [a, b]).ids, [null]);
  // reopened and a new reply for A arrives: A
  assert.deepEqual(run(r.state, [looking(3756.006)], [a, b, a2]).ids, ["A"]);
  // the player element gone, or the video detached: let go at once
  r = run(null, [looking(3756.006)], [a, b]);
  assert.deepEqual(run(r.state, [looking(null, { player: "gone" }), looking(3756.006)], [a, b]).ids, [null, null]);
  assert.deepEqual(run(r.state, [looking(null, { attached: false }), looking(3756.006)], [a, b]).ids, [null, null]);
});

test("follow: a new source is a new title, named only by a newer reply (as currentTitle)", () => {
  const a = rep("A", 3756006), b = rep("B", 3756500), longer = rep("B", 4012345);
  let r = run(null, [looking(3756.006)], [a]);
  assert.deepEqual(run(r.state, [looking(4012.345, { src: "s2" })], [a, longer]).ids, ["B"]);
  assert.deepEqual(run(r.state, [looking(3756.006, { src: "s2" })], [a, b]).ids, ["B"]);
  assert.deepEqual(run(r.state, [looking(3756.006, { loads: 2 })], [a, b]).ids, ["B"]);
  assert.deepEqual(run(r.state, [looking(3756.006, { src: "s2" })], [a]).ids, [null]);       // no newer reply fits
  assert.deepEqual(run(r.state, [looking(null, { src: "s2" }), looking(3756.006, { src: "s2" })], [a]).ids, [null, null]);
  assert.deepEqual(run(r.state, [looking(3756.006, { video: other })], [a, b]).ids, ["B"]);  // another element
  // the same source, an ad spliced in, B prefetched: still A
  assert.deepEqual(run(r.state, [looking(3870.12)], [a, b]).ids, ["A"]);
  for (const j of [null, undefined, "x"]) assert.equal(P.follow(j, j, j).id, null);
});
