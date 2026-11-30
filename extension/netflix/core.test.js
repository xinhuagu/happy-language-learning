// node --test extension/netflix/
const test = require("node:test");
const assert = require("node:assert/strict");
const C = require("./core.js");

// four made-up lines, ten seconds apart, four seconds long
const cues = [0, 10, 20, 30].map((s, i) => ({ s, e: s + 4, words: ["w" + i, "x", "y"], wt: [s, s + 1, s + 2], nz: "原" + i }));

test("pickTracks prefers plain subtitles and Simplified Chinese", () => {
  const t = (bcp47, raw, extra = {}) => ({ bcp47, rawTrackType: raw, isNoneTrack: false, isForcedNarrative: false, isImageBased: false, ...extra });
  const list = [t(null, "SUBTITLES", { isNoneTrack: true }), t("en", "CLOSEDCAPTIONS"), t("en", "SUBTITLES"), t("zh-Hant", "SUBTITLES"),
                t("zh-Hans", "SUBTITLES"), t("en", "SUBTITLES", { isForcedNarrative: true })];
  const p = C.pickTracks(list);
  assert.equal(p.en, list[2]);
  assert.equal(p.zh, list[4]);
  assert.equal(C.pickTracks([list[0], list[1], list[3]]).en, list[1]);
  assert.equal(C.pickTracks([list[0], list[1], list[3]]).zh, list[3]);
  assert.deepEqual(C.pickTracks([list[0]]), { en: null, zh: null });
});

test("captures from the previous episode are never chosen", () => {          // Review Focus 1
  const caps = [{ at: 1000, lang: "en", text: "old" }, { at: 60000, lang: "en", text: "new" }, { at: 61000, lang: "en", text: "later" }];
  assert.equal(C.chooseCapture(caps, "en", 65000).text, "new");
  assert.equal(C.chooseCapture(caps, "en", 500000), null);
  assert.equal(C.chooseCapture(caps, "zh-Hans", 65000), null);
  assert.equal(C.latestCapture(caps, "en", 1000).text, "later");
  assert.equal(C.latestCapture(caps, "en", 61000), null);
});

test("restoreTarget finds the user's own choice, including off", () => {      // Review Focus 2
  const none = { isNoneTrack: true, bcp47: null }, cc = { bcp47: "en", rawTrackType: "CLOSEDCAPTIONS" }, zh = { bcp47: "zh-Hans", rawTrackType: "SUBTITLES" };
  assert.equal(C.restoreTarget({ none: true }, [none, cc, zh]), none);
  assert.equal(C.restoreTarget({ bcp47: "zh-Hans", rawTrackType: "SUBTITLES" }, [none, cc, zh]), zh);
  assert.equal(C.restoreTarget({ bcp47: "en", rawTrackType: "SUBTITLES" }, [none, cc, zh]), cc);
  assert.equal(C.restoreTarget({ bcp47: "ko", rawTrackType: "SUBTITLES" }, [none, cc, zh]), null);
});

test("cueAt, wantRange, jumpTarget", () => {
  assert.equal(C.cueAt(cues, 12), 1);
  assert.equal(C.cueAt(cues, 14.5), 1);
  assert.equal(C.cueAt(cues, 15), -1);
  assert.equal(C.cueAt(cues, -1), -1);
  assert.deepEqual(C.wantRange(cues, 12, 10), [1, 3]);
  assert.deepEqual(C.wantRange(cues, 99, 10), [0, 0]);
  assert.deepEqual(C.wantRange(cues, 0), [0, 4]);
  assert.equal(C.jumpTarget(cues, 12, 1), 20);
  assert.equal(C.jumpTarget(cues, 12, -1), 10);
  assert.equal(C.jumpTarget(cues, 10.5, -1), 0);
  assert.equal(C.jumpTarget(cues, 35, 1), 30);
});

test("buildIndex orders entries by first appearance and counts occurrences", () => {
  const lines = {};
  assert.equal(C.mergeLines(lines, [{ i: 2, zh: "二", items: [{ a: 0, b: 0, head: "Late", pos: "n.", ipa: "", zh: "晚" }] },
                                    { i: 0, zh: "", items: [{ a: 1, b: 2, head: "early", pos: "v.", ipa: "", zh: "早" }, { a: 0, b: 0, head: "late", pos: "n.", ipa: "", zh: "晚" }] }]), true);
  assert.equal(C.mergeLines(lines, []), false);
  const { entries, hits, occ } = C.buildIndex(cues, lines);
  assert.deepEqual(entries.map(e => [e.head, e.count]), [["late", 2], ["early", 1]]);
  assert.deepEqual(hits.map(h => [h.t, h.e, h.n, h.c]), [[0, 0, 0, 0], [1, 1, 0, 0], [20, 0, 1, 2]]);
  assert.equal(occ[0].length, 2);
  assert.equal(hits[2].seen, 1);
  assert.equal(C.nextOccurrence(occ[0], cues, 5).c, 2);
  assert.equal(C.nextOccurrence(occ[0], cues, 25).c, 0);
  assert.equal(C.zhFor(cues[0], lines[0]), "原0");
  assert.equal(C.zhFor(cues[2], lines[2]), "二");
  assert.equal(C.zhFor(cues[1], undefined), "原1");
});

test("keys are left alone while typing or with modifiers", () => {             // Review Focus 5
  const k = (key, extra = {}) => C.handlesKey({ key, ctrlKey: false, altKey: false, metaKey: false, target: { tagName: "DIV" }, ...extra });
  assert.deepEqual(["r", "A", "d", "c", "L", "h"].map(x => k(x)), ["replay", "prev", "next", "zh", "panel", "toggle"]);
  assert.equal(k("r", { ctrlKey: true }), null);
  assert.equal(k("a", { target: { tagName: "INPUT" } }), null);
  assert.equal(k("a", { target: { tagName: "DIV", isContentEditable: true } }), null);
  assert.equal(k(" "), null);
  assert.equal(k("ArrowLeft"), null);
});

test("clicking a mark sets it, clicking the same one again takes it back", () => {
  assert.equal(C.toggleVote(undefined, "up"), "up");
  assert.equal(C.toggleVote("up", "up"), null);
  assert.equal(C.toggleVote("up", "down"), "down");
  assert.equal(C.toggleVote("down", "down"), null);
});

test("comma and full stop mark the current word", () => {   // neighbours on German and US keyboards alike
  const k = (key, extra = {}) => C.handlesKey({ key, ctrlKey: false, altKey: false, metaKey: false, target: { tagName: "DIV" }, ...extra });
  assert.equal(k(","), "up");
  assert.equal(k("."), "down");
  assert.equal(k(",", { ctrlKey: true }), null);
  assert.equal(k(".", { target: { tagName: "INPUT" } }), null);
  assert.equal(k(";"), null);
});

test("titleOf names the show and the episode being played", () => {
  const show = { title: "瑞克和莫蒂", type: "show", currentEpisode: 80098734,
                 seasons: [{ seq: 1, episodes: [{ id: 80098733, title: "试播集" }, { id: 80098734, title: "割草机狗" }] }] };
  assert.equal(C.titleOf(show, "80098733"), "瑞克和莫蒂 - 试播集");      // the episode asked for, not the one the account is on
  assert.equal(C.titleOf(show, "1"), "瑞克和莫蒂");
  assert.equal(C.titleOf({ title: "Sinners", type: "movie" }, "5"), "Sinners");
  assert.equal(C.titleOf({ title: "X", seasons: [{ episodes: [{ id: 7, title: "X" }] }] }, "7"), "X");
  for (const junk of [null, undefined, "x", {}, { title: 5 }, { title: "A", seasons: "no" }]) assert.equal(typeof C.titleOf(junk, "1"), "string");
  assert.equal(C.titleOf(null, "1"), "");
});
