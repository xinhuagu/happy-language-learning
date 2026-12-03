// node --test extension/sites/youtube/tracks.test.js
const test = require("node:test");
const assert = require("node:assert/strict");
const C = require("./tracks.js");

const t = (languageCode, kind) => ({ languageCode, kind, baseUrl: `https://www.youtube.com/api/timedtext?v=abc&lang=${languageCode}` + (kind ? `&kind=${kind}` : "") });

test("pickTracks takes written English and Simplified Chinese before the others", () => {
  const list = [t("de"), t("en", "asr"), t("en-GB"), t("en"), t("zh-TW"), t("zh-CN")];
  const p = C.pickTracks(list);
  assert.equal(p.en, list[3]);
  assert.equal(p.zh, list[5]);
  assert.equal(p.auto, false);
  assert.equal(p.heard, list[1]);
  assert.equal(C.pickTracks([list[2], list[4]]).en, list[2]);
  assert.equal(C.pickTracks([list[2], list[4]]).zh, list[4]);
  assert.equal(C.pickTracks([t("en-AU"), t("zh-MO")]).en.languageCode, "en-AU");
  assert.equal(C.pickTracks([t("en-AU"), t("zh-MO")]).zh.languageCode, "zh-MO");
});

test("pickTracks: recognised speech is not English to learn from, and it says so", () => {
  assert.deepEqual(C.pickTracks([t("en", "asr"), t("zh-CN")]), { en: t("en", "asr"), zh: t("zh-CN"), heard: null, auto: true });
  assert.deepEqual(C.pickTracks([t("de"), t("de", "asr")]), { en: null, zh: null, heard: null, auto: false });
  for (const bad of [null, undefined, "x", [null, {}, { languageCode: "en" }]]) assert.deepEqual(C.pickTracks(bad), { en: null, zh: null, heard: null, auto: false });
});

test("requestFor: the player's latest subtitle request for this video", () => {
  const seen = ["https://www.youtube.com/api/timedtext?v=abc&lang=en&pot=1", "/api/timedtext?v=xyz&pot=2", "https://www.youtube.com/api/timedtext?v=abc&lang=de&pot=3",
                "https://www.youtube.com/youtubei/v1/player?v=abc", "https://evil.example/api/timedtext?v=abc&pot=9", 7];
  assert.equal(C.requestFor(seen, "abc"), seen[2]);
  assert.equal(C.requestFor(seen, "xyz"), seen[1]);
  assert.equal(C.requestFor(seen, "none"), null);
  assert.equal(C.requestFor(null, "abc"), null);
  // one that went out before the player had its token is the last to be tried
  assert.equal(C.requestFor([seen[0], "/api/timedtext?v=abc&lang=en"], "abc"), seen[0]);
  assert.equal(C.requestFor(["/api/timedtext?v=abc&lang=en"], "abc"), "/api/timedtext?v=abc&lang=en");
  assert.equal(C.videoOf("https://evil.example/api/timedtext?v=abc"), null);
});

test("fileUrl: the track's address with what the player's request had more, as TTML", () => {
  const request = "https://www.youtube.com/api/timedtext?v=abc&lang=en&fmt=json3&pot=TOKEN&c=WEB&tlang=fr";
  const u = new URL(C.fileUrl(t("zh-CN"), request));
  assert.equal(u.origin + u.pathname, "https://www.youtube.com/api/timedtext");
  assert.deepEqual(Object.fromEntries(u.searchParams), { v: "abc", lang: "zh-CN", fmt: "ttml", pot: "TOKEN", c: "WEB" });
  assert.equal(new URL(C.fileUrl(t("en", "asr"), request)).searchParams.get("kind"), "asr");
  assert.equal(C.fileUrl(t("en"), "https://www.youtube.com/api/timedtext?v=other&pot=1"), null);
  assert.equal(C.fileUrl({ languageCode: "en", baseUrl: "https://evil.example/api/timedtext?v=abc" }, request), null);
  assert.equal(C.fileUrl(null, request), null);
  assert.equal(C.fileUrl(t("en"), null), null);
});

test("fileUrl: what names the track the player asked for is not carried over to another track", () => {
  // the player asked for a written track named "CC1": a track without that name would come back empty
  const written = "https://www.youtube.com/api/timedtext?v=abc&lang=en&name=CC1&pot=TOKEN";
  const heard = new URL(C.fileUrl(t("en", "asr"), written));
  assert.deepEqual(Object.fromEntries(heard.searchParams), { v: "abc", lang: "en", kind: "asr", pot: "TOKEN", fmt: "ttml" });
  // it asked for recognised speech: the written track is not turned into that
  const asr = "https://www.youtube.com/api/timedtext?v=abc&lang=en&kind=asr&pot=TOKEN";
  assert.equal(new URL(C.fileUrl(t("en"), asr)).searchParams.has("kind"), false);
});

test("the phone's site, m.youtube.com: its subtitle requests count, and files are asked for where the player asked", () => {
  const request = "https://m.youtube.com/api/timedtext?v=abc&lang=en&pot=TOKEN&c=MWEB";
  assert.equal(C.videoOf(request), "abc");
  assert.equal(C.requestFor([request], "abc"), request);
  const u = new URL(C.fileUrl(t("zh-CN"), request));   // the track's own address names www
  assert.equal(u.origin + u.pathname, "https://m.youtube.com/api/timedtext");
  assert.deepEqual(Object.fromEntries(u.searchParams), { v: "abc", lang: "zh-CN", fmt: "ttml", pot: "TOKEN", c: "MWEB" });
  assert.equal(C.videoOf("https://music.youtube.com/api/timedtext?v=abc"), null);
});
