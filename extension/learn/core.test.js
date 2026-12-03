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

// a programme of 3750 s after a 6.006 s card, with three places where an interruption may be spliced in
const desc = { lead: 6.006, breaks: [804.637, 1881.421, 2917.456], length: 3756.006 };
const near = (a, b) => Math.abs(a - b) < 1e-6;
const sameSpliced = (got, want) => {
  assert.deepEqual(Object.keys(got).sort(), Object.keys(want).sort());
  for (const k of Object.keys(want)) assert.ok(Math.abs(got[k] - want[k]) < 0.001, `${k}: ${got[k]}`);
};

test("timeline: nothing spliced, the clock runs ahead by the lead only", () => {
  assert.ok(near(C.contentTime(desc, {}, 206.006), 200));
  assert.ok(C.contentTime(desc, {}, 3) < 0);
  assert.equal(C.cueAt(cues, C.contentTime(desc, {}, 3)), -1);
  assert.ok(near(C.videoTime(desc, {}, 900), 906.006));   // a break not spliced takes no time
  assert.equal(C.contentTime(null, {}, 55), 55);
  assert.equal(C.videoTime(null, {}, 55), 55);
  assert.equal(C.contentTime(undefined, undefined, 55), 55);
});

test("noteDuration: growth of the duration near a break is an interruption spliced in there", () => {
  const s = C.noteDuration(desc, {}, 3870.12, 1872);
  sameSpliced(s, { 1: 114.114 });
  assert.ok(near(C.contentTime(desc, s, 1880), 1873.994));
  assert.equal(C.contentTime(desc, s, 1900), null);            // inside the interruption
  assert.ok(near(C.contentTime(desc, s, 2039.2), 1919.08));
  assert.ok(near(C.videoTime(desc, s, 1919.08), 2039.2));
  assert.ok(near(C.videoTime(desc, s, 1000), 1006.006));
  // the edges: the interruption starts at lead + break and ends its length later
  assert.equal(C.contentTime(desc, s, 6.006 + 1881.421), null);
  assert.ok(near(C.contentTime(desc, s, 6.006 + 1881.421 + s[1]), 1881.421));
});

test("noteDuration: taken across a break by a jump, and a second interruption later", () => {
  const s = C.noteDuration(desc, {}, 3844.094, 906);
  sameSpliced(s, { 0: 88.088 });
  assert.ok(near(C.contentTime(desc, s, 916.78), 822.686));
  const s2 = C.noteDuration(desc, s, 3958.208, 1960);   // break 1 is then at 1975.515, nearer than break 2
  sameSpliced(s2, { 0: 88.088, 1: 114.114 });
  sameSpliced(s, { 0: 88.088 });                        // the state given is not changed
  assert.equal(C.contentTime(desc, s2, 1980), null);
  assert.ok(near(C.contentTime(desc, s2, 2110), 2110 - 6.006 - 88.088 - 114.114));
});

test("noteDuration: an interruption found late (mode was off) goes to the latest break already reached", () => {
  // the viewer is at video 2500, past break 1 (1887.427) and 423 s before break 2: break 1, not the nearer break 2
  const s = C.noteDuration(desc, {}, 3870.12, 2500);
  sameSpliced(s, { 1: 114.114 });
  assert.ok(near(C.contentTime(desc, s, 2500), 2379.88));
  // up to 60 s ahead still counts as reached (it is spliced in shortly before the playhead gets there)
  sameSpliced(C.noteDuration(desc, {}, 3870.12, 1830), { 1: 114.114 });
  sameSpliced(C.noteDuration(desc, {}, 3870.12, 1826), { 0: 114.114 });
  // before every break: the nearest one
  sameSpliced(C.noteDuration(desc, {}, 3844.094, 100), { 0: 88.088 });
  // a break already taken is skipped: the latest one reached without an entry
  sameSpliced(C.noteDuration(desc, { 1: 114.114 }, 3870.12 + 50, 3500), { 1: 114.114, 2: 50 });
  sameSpliced(C.noteDuration(desc, { 1: 114.114, 2: 50 }, 3870.12 + 50 + 30, 3500), { 0: 30, 1: 114.114, 2: 50 });
});

test("noteDuration: no growth, small growth or junk leave the state as it is; shrinking resets it", () => {
  const s = { 1: 114.114 };
  assert.equal(C.noteDuration(desc, s, 3870.12, 1000), s);
  assert.equal(C.noteDuration(desc, s, 3870.5, 1000), s);       // under 0.5 s more
  assert.equal(C.noteDuration(desc, s, 3873.12, 1000), s);      // 3 s more: noise, an interruption is far longer
  const none = {};
  assert.equal(C.noteDuration(desc, none, 3757.4, 10), none);   // a video 1.4 s longer than its reply: nothing spliced
  assert.equal(C.noteDuration(desc, s, 3866.12, 1000), s);      // 4 s less: noise too, not a rebuilt timeline
  assert.equal(C.noteDuration(desc, s, NaN, 1000), s);
  assert.equal(C.noteDuration(desc, s, undefined, 1000), s);
  assert.equal(C.noteDuration(desc, s, 4000, NaN), s);           // no playhead: no break can be chosen
  assert.equal(C.noteDuration(null, s, 4000, 1000), s);
  const all = { 0: 1, 1: 1, 2: 1 };
  assert.equal(C.noteDuration(desc, all, 3756.006 + 3 + 50, 1000), all);   // every break has one already
  assert.deepEqual(C.noteDuration(desc, s, 3756.006, 1000), {});
  assert.deepEqual(s, { 1: 114.114 });
  const empty = {};
  assert.equal(C.noteDuration(desc, empty, 3000, 1000), empty);   // nothing to reset
  for (const j of [null, "x", 5, { 1: "x", 9: 3 }]) assert.doesNotThrow(() => C.noteDuration(desc, j, 3870.12, 1872));
  sameSpliced(C.noteDuration(desc, null, 3870.12, 1872), { 1: 114.114 });
});

test("sameStretch: no break between two programme times", () => {
  assert.equal(C.sameStretch(desc, 100, 700), true);
  assert.equal(C.sameStretch(desc, 700, 900), false);
  assert.equal(C.sameStretch(desc, 900, 1800), true);
  assert.equal(C.sameStretch(desc, 804.637, 900), true);
  assert.equal(C.sameStretch(desc, 900, 804.637), true);
  assert.equal(C.sameStretch(desc, 804, 804.637), false);
  assert.equal(C.sameStretch(desc, -3, 700), true);              // before the lead is over
  assert.equal(C.sameStretch(null, 1, 99999), true);
  assert.equal(C.sameStretch(desc, null, 700), false);
  assert.equal(C.sameStretch(desc, 700, NaN), false);
});

test("timeline cleans a description, anything unusable is no description", () => {
  assert.deepEqual(C.timeline(desc), desc);
  assert.notEqual(C.timeline(desc), desc);
  for (const j of [null, undefined, "x", 5, {}, [], { lead: -1, breaks: [], length: 10 }, { lead: 0, breaks: [], length: 0 },
                   { lead: 0, breaks: [5, "x"], length: 10 }, { lead: 0, breaks: [5, 0], length: 10 }, { lead: NaN, breaks: [], length: 10 },
                   { lead: 0, breaks: "x", length: 10 }, { lead: 0, breaks: [Infinity], length: 10 }])
    assert.equal(C.timeline(j), null, JSON.stringify(j));
  const raw = { lead: 0, breaks: [30, 10, 20], length: 100 };
  assert.deepEqual(C.timeline(raw), { lead: 0, breaks: [10, 20, 30], length: 100 });
  assert.deepEqual(raw.breaks, [30, 10, 20]);
  assert.deepEqual(C.timeline({ lead: 0, breaks: [], length: 97 }), { lead: 0, breaks: [], length: 97 });
  // junk handed straight to the clock functions counts as no description
  assert.equal(C.contentTime({ lead: "x" }, {}, 12), 12);
  assert.equal(C.videoTime("x", null, 12), 12);
  assert.equal(C.sameStretch({}, 1, 2), true);
});

test("sameBreaks: remembered interruptions hold only for the list of breaks they were recorded against", () => {
  assert.equal(C.sameBreaks([804.637, 1881.421, 2917.456], [804.637, 1881.421, 2917.456]), true);
  assert.equal(C.sameBreaks([804.637, 1881.421, 2917.456], [1881.421, 2917.456]), false);   // a passed break left out
  assert.equal(C.sameBreaks([804.637, 1881.421], [804.637, 1900]), false);
  assert.equal(C.sameBreaks([], []), true);
  assert.equal(C.sameBreaks(null, null), true);   // no timeline either time
  assert.equal(C.sameBreaks(null, []), true);
  assert.equal(C.sameBreaks(null, [10]), false);
  for (const j of [undefined, "x", 5, {}]) assert.equal(C.sameBreaks(j, [10]), false);
});

test("wordsFor: the line in ordinary case once it has one, when it is the same number of words", () => {
  const cue = { words: ["I", "KNOW", "MICHAEL."] };
  assert.deepEqual(C.wordsFor(cue, undefined), cue.words);
  assert.deepEqual(C.wordsFor(cue, { items: [] }), cue.words);
  assert.deepEqual(C.wordsFor(cue, { en: ["I", "know", "Michael."] }), ["I", "know", "Michael."]);
  assert.deepEqual(C.wordsFor(cue, { en: ["I", "know"] }), cue.words);
});

test("wordsFor: a line in capitals the server has not got to is shown in rough ordinary case", () => {
  const cue = { words: ["I", "KNOW", "MICHAEL."] };
  assert.deepEqual(C.wordsFor(cue, undefined, ["I", "know", "michael."]), ["I", "know", "michael."]);
  assert.deepEqual(C.wordsFor(cue, { en: ["I", "know", "Michael."] }, ["I", "know", "michael."]), ["I", "know", "Michael."]);
  assert.deepEqual(C.wordsFor(cue, undefined, ["I"]), cue.words);
});

test("plainCase: a file in capitals in lower case, sentences and I with a capital", () => {
  const cues = [["LOOK,", "MAN.", "I", "TOLD", "CARL"], ["THAT", "I'M", "NOT", "GOING."], ["-WHAT?", "-IT'S", "OK!"], ["AH!"], ["I'VE", "BEEN.", "I'M", "HERE."],
                ["( flies", "buzzing )"], ["\"HELLO,\"", "HE", "SAID."]].map(words => ({ words }));
  assert.deepEqual(C.plainCase(cues), [
    ["Look,", "man.", "I", "told", "carl"], ["that", "I'm", "not", "going."], ["-What?", "-It's", "OK!"], ["Ah!"], ["I've", "been.", "I'm", "here."],
    undefined, ["\"Hello,\"", "he", "said."]]);
});

test("plainCase: nothing for a file in ordinary case, even with a shouted line", () => {
  assert.equal(C.plainCase([["Oh", "no."], ["STOP", "IT!"], ["Fine."]].map(words => ({ words }))), null);
});

test("buildIndex counts a phrase that runs over two lines once", () => {
  const it = { head: "not too shabby", pos: "idiom", ipa: "", zh: "不赖" };
  const lines = { 0: { zh: "", items: [{ ...it, a: 1, b: 2 }] }, 1: { zh: "", items: [{ ...it, a: 0, b: 0, cont: true }] } };
  const { entries, hits } = C.buildIndex(cues, lines);
  assert.deepEqual(entries.map(e => [e.head, e.count]), [["not too shabby", 1]]);
  assert.deepEqual(hits.map(h => h.c), [0]);
});
