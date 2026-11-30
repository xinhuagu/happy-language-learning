// node --test extension/learn/core.test.js
const test = require("node:test");
const assert = require("node:assert/strict");
const C = require("./core.js");

// four made-up lines, ten seconds apart, four seconds long
const cues = [0, 10, 20, 30].map((s, i) => ({ s, e: s + 4, words: ["w" + i, "x", "y"], wt: [s, s + 1, s + 2], nz: "原" + i }));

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

test("keys are left alone while typing or with modifiers", () => {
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

test("wordKey is one definition of a word's key; buildIndex groups by it", () => {
  assert.equal(C.wordKey("  Run Late "), "run late");
  const lines = { 0: { zh: "", items: [{ a: 0, b: 0, head: "Fancy ", pos: "adj.", ipa: "", zh: "花哨" }, { a: 1, b: 1, head: "fancy", pos: "adj.", ipa: "", zh: "花哨" }] } };
  const { entries } = C.buildIndex(cues, lines);
  assert.equal(entries.length, 1);
  assert.equal(entries[0].count, 2);
});

test("contentTime and videoTime: the video clock may run ahead of the subtitles", () => {
  assert.ok(Math.abs(C.contentTime(206.006, 6.006) - 200) < 1e-9);
  assert.ok(Math.abs(C.videoTime(200, 6.006) - 206.006) < 1e-9);
  assert.equal(C.contentTime(5, undefined), 5);
  assert.equal(C.videoTime(5, undefined), 5);
  assert.ok(C.contentTime(3, 6.006) < 0);
  assert.equal(C.cueAt(cues, C.contentTime(3, 6.006)), -1);
});
