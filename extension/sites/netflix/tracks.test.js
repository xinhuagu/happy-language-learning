// node --test extension/sites/netflix/tracks.test.js
const test = require("node:test");
const assert = require("node:assert/strict");
const C = require("./tracks.js");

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
