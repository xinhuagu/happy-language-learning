# Shared Learning Layer, Word Marks That Take Effect, Prime Video Spike — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the language-learning logic one site-independent layer used by Netflix mode, the local/YouTube player and future sites; make 👍/👎 word marks change what is shown and picked; find out by a spike whether Prime Video can be attached.

**Architecture:** Server: `learning.py` (word splitting, word identity, marks, hiding marked words, prompt examples), `subtitles.py` (subtitle files → timed lines), `stream.py` (line-by-line translation of whatever is playing, keyed by `site` + `id`). Extension: `learn/` (shared logic, overlay, controller) and `sites/<name>/` (one small adapter per site). Hiding of 👎 words happens on the server when data is handed out; nothing stored on disk is rewritten.

**Tech Stack:** Python 3.10+ standard library, pytest (`uv run --with pytest python -m pytest`), Chrome MV3 extension in plain JavaScript, `node --test <file>`.

**Spec:** `docs/superpowers/specs/2026-11-30-shared-learning-layer-and-prime-design.md` — read it first. This plan covers its stages 1 and 2 and the spike of stage 3. The Prime adapter itself gets its own plan once the spike has answered the open questions.

## Global Constraints

- Existing data stays usable untouched: `data/nf-*/cues.json` and `lines.json`, `data/word-feedback.json` (same file, same format), every local `data/*/data.json`. Never rename or rewrite them as part of this work.
- A word's identity is `learning.key(head)` = `head.strip().lower()`, defined once; marks, word-list grouping and hiding all call it.
- With no marks at all, every prompt sent to Claude is byte-for-byte what it is today. For Netflix the reference block still reads "Netflix 官方中文字幕".
- Site codes: `nf` (Netflix), `pv` (Prime Video). Folder: `data/<site>-<id>/`.
- An `id` becomes a folder name: letters, digits, `.`, `_`, `-`; 1–80 characters; not starting with `.`.
- The three "never" rules of the spec (§2) hold for every site: any failure falls back to the site as it is; the viewer's site settings are never changed silently; a refused passage is not re-asked in other words.
- No Claude / AI attribution lines in commit messages.
- Run the JS tests per file (`node --test extension/learn/core.test.js`); the directory form fails on Node 24.
- The server the user watches with runs from this folder (port 8765). Do not restart it or reload the extension before a stage's manual check; say so when you do.

## Review Focus

1. A mark stored as `"fancy"` and an item whose head is `"Fancy "` — the item is hidden all the same (Task 4).
2. A local `data.json` where a hidden entry sits in the middle of `entries` and one line loses all its items — remaining `items[].e` point at the right entries, `n` and `count` are unchanged, the line stays (Task 4).
3. An `id` of `".."`, `"a/b"`, `""`, 81 characters, or `".x"`, and an unknown `site` — 400, and no folder is created (Task 2).
4. `word-feedback.json` damaged by hand, or with entries missing fields — `hidden()`, `listing()` and `examples()` return something usable instead of raising (Tasks 4, 5).
5. 👎 then taking it back while an episode is open — lines delivered after the take-back contain the word again: the hidden set is read at each reply, never cached (Task 4).

---

## Stage 1 — moving house (behaviour unchanged)

### Task 1: `learning.py` and `subtitles.py`

**Files:**
- Create: `learning.py`, `subtitles.py`, `tests/test_learning.py`, `tests/test_subtitles.py`
- Modify: `netflix.py` (imports the moved names instead of defining them), `hel.py` (`assemble` uses `learning.key`)
- Delete: `tests/test_netflix_cues.py`, `tests/test_feedback.py` (their tests move, unchanged in substance)

**Interfaces — produces:**
- `subtitles.parse_ttml(xml: str) -> list[{"s","e","text"}]` and `subtitles.fallback_zh(en, zh) -> list[str]` — moved as they are.
- `learning.english_cues(raw) -> list[{"s","e","words","wt"}]` — moved as it is.
- `learning.key(head: str) -> str` — `head.strip().lower()`.
- `learning.Marks(path, clock=time.time)` — today's `netflix.Feedback`, renamed; `votes()` and `set(head, vote, pos="", zh="", source="")` unchanged; keys come from `learning.key`.

- [ ] **Step 1:** Move the tests of `test_netflix_cues.py` into `tests/test_subtitles.py` (parse_ttml, fallback_zh) and `tests/test_learning.py` (english_cues), and those of `test_feedback.py` into `tests/test_learning.py`, calling the new module names. Add:

```python
def test_key_is_the_word_without_case_or_outer_space():
    assert learning.key("  Run Late ") == "run late"
```

- [ ] **Step 2:** Run `uv run --with pytest python -m pytest tests/test_learning.py tests/test_subtitles.py -q` — fails: no module `learning`.
- [ ] **Step 3:** Create the two modules by moving the code out of `netflix.py`; `netflix.py` imports `parse_ttml`, `fallback_zh`, `english_cues` and keeps `Feedback = learning.Marks` until Task 2. In `hel.assemble` replace `head.lower()` by `learning.key(head)`.
- [ ] **Step 4:** Whole suite passes (`uv run --with pytest python -m pytest -q`).
- [ ] **Step 5:** Commit: `Learning layer: word splitting, word identity and marks in their own module`.

### Task 2: `stream.py` and the site-independent API

**Files:**
- Create: `stream.py`, `tests/test_stream_store.py`, `tests/test_stream_http.py`
- Modify: `hel.py` (globals, routes, docstrings)
- Delete: `netflix.py`, `tests/test_netflix_store.py`, `tests/test_netflix_http.py`

**Interfaces — consumes:** Task 1. **Produces:**
- `stream.SITES: dict[str, str]` = `{"nf": "Netflix", "pv": "Prime Video"}`.
- `stream.valid_id(vid) -> bool` — the Global Constraints rule.
- `stream.Store(data_dir, annotate=annotate.annotate_lines, model="sonnet", workers=WORKERS, run=None, clock=time.monotonic)` with `open(site, vid, title, en_ttml, zh_ttml) -> dict` and `sync(site, vid, start, end, since) -> dict | None`. Same replies as today. Episodes are held by `(site, vid)`; the folder is `f"{site}-{vid}"`.
- The reference block names the site: `"参考译文（{name} 官方中文字幕在同一时间段的内容；…"` with `name = SITES[site]`.
- `hel.STREAM`, `hel.MARKS` (were `NETFLIX`, `FEEDBACK`).
- `POST /api/stream/open {site, id, title, en, zh}`, `POST /api/stream/sync {site, id, start, end, since}`, `POST /api/words/vote {head, vote, pos, zh, source}` → `{votes}`. `source` is a free string, at most 120 characters, may be empty. `/api/netflix/*` is gone (404).

- [ ] **Step 1:** Move the store and HTTP tests to the new files, passing `"nf"` as site and the new paths. Add:

```python
def test_a_folder_written_before_sites_existed_is_still_read(tmp_path):
    # written by the old code as data/nf-123
    st, _, jobs = make(tmp_path); st.open("nf", "123", "T", ttml(5), None); st.sync("nf", "123", 0, 5, 0); drain(jobs)
    assert (tmp_path / "nf-123" / "lines.json").is_file()

def test_sites_do_not_share_ids(tmp_path):
    st, _, _ = make(tmp_path)
    st.open("nf", "123", "N", ttml(5), None); st.open("pv", "123", "P", ttml(7), None)
    assert len(st.open("nf", "123", "", ttml(5), None)["cues"]) == 5 and (tmp_path / "pv-123").is_dir()

def test_reference_names_the_site(tmp_path):   # "Netflix 官方中文字幕" for nf, "Prime Video 官方中文字幕" for pv

@pytest.mark.parametrize("vid", ["..", "a/b", "", "x" * 81, ".x", "a\\b"])
def test_ids_that_are_not_folder_names_are_refused(server, tmp_path, vid):   # Review Focus 3
    # POST /api/stream/open with this id -> 400; list(tmp_path.iterdir()) unchanged

def test_unknown_site_is_refused(server):        # site "xx" -> 400
def test_prime_style_id_is_accepted(server):     # id "0G0P6ZAGVW8MMVO6FNEERP69UK", site "pv" -> 200
def test_old_netflix_paths_are_gone(server):     # POST /api/netflix/open -> 404
```

- [ ] **Step 2:** Run the two new test files — fail: no module `stream`.
- [ ] **Step 3:** Create `stream.py` from `netflix.Store`/`_Episode` with the signatures above; update `hel.py`.
- [ ] **Step 4:** Whole suite passes. `grep -rn -i netflix *.py tests/` shows only `stream.SITES`, comments that explain history, and test data.
- [ ] **Step 5:** Commit: `Stream store: line-by-line translation for any site, keyed by site and id`.

### Task 3: extension split into `learn/` and `sites/netflix/`

**Files:**
- Move (`git mv`): `extension/netflix/overlay.js`, `overlay.css`, `demo.html` → `extension/learn/`; `content.js` → `extension/learn/controller.js`; `page.js` → `extension/sites/netflix/page.js`
- Create: `extension/learn/core.js`, `extension/learn/core.test.js`, `extension/sites/netflix/tracks.js`, `extension/sites/netflix/tracks.test.js`, `extension/sites/netflix/site.js`, `extension/sites/netflix/site.css`
- Modify: `extension/manifest.json` (script paths, version `0.4.0`), `extension/background.js`
- Delete: `extension/netflix/`

**Interfaces — produces:**
- `HELCore` (`learn/core.js`): `lastAtOrBefore, cueAt, wantRange, jumpTarget, zhFor, mergeLines, buildIndex, nextOccurrence, handlesKey, toggleVote` — unchanged.
- `HELNetflix` (`sites/netflix/tracks.js`): `pickTracks, chooseCapture, latestCapture, restoreTarget, titleOf` — unchanged; `page.js` calls these.
- `HELSite` (`sites/<name>/site.js`, isolated world), what the controller needs from a site:

```js
globalThis.HELSite = {
  site: "nf",
  watching: () => boolean,            // is this a page where something plays
  container: () => Element | null,    // where the overlay goes
  video: () => HTMLVideoElement | null,
};
```

- Messages between `controller.js` and a site's `page.js` stay as they are (`tracks`, `movie`, `seek`, event `movie`).
- `site.css`: the rule that hides the site's own subtitles while `html.hel-on` is set; nothing site-specific remains in `learn/overlay.css`.
- `controller.js` calls `/api/stream/open|sync` with `site: HELSite.site` and `/api/words/vote` with `source: HELSite.site + "-" + id`.
- `background.js`: `const SITES = [{ origin: "https://www.netflix.com/", watch: url => url.startsWith("https://www.netflix.com/watch/") }]`; messages are accepted from a tab on any listed origin; the toolbar button toggles on any listed watch page; the allowed paths are the three of Task 2.

- [ ] **Step 1:** Split `core.test.js`: tests of the five Netflix functions go to `sites/netflix/tracks.test.js`, the rest to `learn/core.test.js`. Run both — fail: modules not found.
- [ ] **Step 2:** Do the moves and the split; write `site.js`; replace every direct use of Netflix selectors and `location.pathname` in `controller.js` by `HELSite`.
- [ ] **Step 3:** Both JS test files pass; `grep -rn -i netflix extension/learn` prints nothing.
- [ ] **Step 4 (manual, with the user's browser):** restart the local server, reload the extension, open a Netflix episode already watched. Check: translations and word list are there at once, existing 👍/👎 show, keys R A D C L H `,` `.` work, H off shows Netflix's own subtitles again, and `git status` plus the file list of that `data/nf-<id>/` show nothing added or missing.
- [ ] **Step 5:** Commit: `Extension: the overlay and its logic are shared, Netflix is one site among others`.

---

## Stage 2 — marks take effect

### Task 4: 👎 words are not handed out

**Files:** Modify `learning.py`, `stream.py`, `hel.py`; tests in `tests/test_learning.py`, `tests/test_stream_store.py`, `tests/test_stream_http.py`

**Interfaces — produces:**
- `Marks.hidden() -> frozenset[str]` — keys marked `"down"`.
- `Marks.listing() -> list[dict]` — `{"head","vote","pos","zh","source","at"}` per word, newest first; entries that are not usable are left out.
- `learning.visible_items(items: list[dict], hidden) -> list[dict]` — stream items (`{"a","b","head",…}`) without those whose `key(head)` is hidden.
- `learning.without_hidden(data: dict, hidden) -> dict` — a copy of a local `data.json` without the hidden entries: `entries` filtered, every `cues[].items[].e` renumbered, items of hidden entries removed; `n`, `count`, and everything else unchanged; the input is not modified.
- `stream.Store(..., hidden=lambda: frozenset())` — every line in an `open` or `sync` reply has its items passed through `visible_items(items, hidden())`; what is saved in `lines.json` is not filtered.
- `GET /api/data/<id>` answers `without_hidden(data, MARKS.hidden())` plus `"votes": MARKS.votes()`.
- `GET /api/words` → `{"words": MARKS.listing()}` (local requests only).

- [ ] **Step 1: tests**

```python
def test_hidden_matches_whatever_the_capitals_and_spaces(tmp_path):          # Review Focus 1
    m = learning.Marks(tmp_path / "w.json"); m.set("fancy", "down")
    assert learning.visible_items([{"a": 0, "b": 0, "head": "Fancy "}, {"a": 1, "b": 1, "head": "kedgeree"}], m.hidden()) \
        == [{"a": 1, "b": 1, "head": "kedgeree"}]

def test_without_hidden_renumbers_and_keeps_the_rest():                      # Review Focus 2
    data = {"title": "T", "entries": [{"head": "a", "count": 1}, {"head": "b", "count": 2}, {"head": "c", "count": 1}],
            "cues": [{"s": 0, "items": [{"a": 0, "b": 0, "e": 1, "n": 0}]},
                     {"s": 1, "items": [{"a": 0, "b": 0, "e": 0, "n": 0}, {"a": 2, "b": 2, "e": 2, "n": 0}, {"a": 4, "b": 4, "e": 1, "n": 1}]}]}
    out = learning.without_hidden(data, frozenset({"b"}))
    assert [e["head"] for e in out["entries"]] == ["a", "c"] and out["entries"][1]["count"] == 1
    assert out["cues"][0]["items"] == [] and [it["e"] for it in out["cues"][1]["items"]] == [0, 1]
    assert len(data["entries"]) == 3 and out["title"] == "T"

def test_a_damaged_marks_file_hides_nothing_and_lists_nothing(tmp_path):     # Review Focus 4
    # file content '{"x": 5, "y": {"vote": "down"}, "z": {"head": "z", "vote": "sideways"}}'
    # hidden() == frozenset({"y"}); listing() contains only usable entries; neither raises

def test_stream_reads_the_hidden_set_at_every_reply(tmp_path):               # Review Focus 5
    # hidden = set(); Store(..., hidden=lambda: frozenset(hidden)); translate lines whose item head is "h0"
    # hidden.add("h0") -> sync(since=0) reply has no item with head h0; lines.json still has it
    # hidden.clear()   -> sync(since=0) reply has it again

def test_data_endpoint_leaves_out_marked_words_and_says_the_votes(server):
def test_words_endpoint_lists_marks_newest_first(server):
```

- [ ] **Step 2:** Run — fail. **Step 3:** Implement. **Step 4:** Whole suite passes.
- [ ] **Step 5:** Commit: `Words marked too easy are no longer handed out, on any site or in the local player`.

### Task 5: marks as examples in the prompt

**Files:** Modify `learning.py`, `annotate.py`, `stream.py`, `hel.py`; tests in `tests/test_learning.py`, `tests/test_annotate.py`, `tests/test_stream_store.py`

**Interfaces — produces:**
- `Marks.examples(n=40) -> {"up": [head, …], "down": [head, …]}` — the `n` most recently marked of each kind, newest first.
- `learning.level_note(examples) -> str` — `""` when both lists are empty, otherwise exactly:

```
学习者对以前选出的词的反馈（据此把握选词难度；地道的短语和习语仍然要选）：
- 觉得太简单，不要再选这一类：{down joined by "、"}
- 觉得值得学，选得对：{up joined by "、"}
```
  (a line whose list is empty is left out)
- `annotate.build_prompt(title, cues, start, count, reference="", note=ASR_NOTE, level="")` and `annotate.annotate_lines(…, level="")` — the block goes directly above the `字幕行：` section; `level=""` gives today's prompt exactly.
- `stream.Store(..., level=lambda: "")` — read once per request sent. `hel.annotate_chunk(…, level="")`; `hel add` builds it once per run from `learning.Marks(DATA / "word-feedback.json")`. The server passes `level=lambda: learning.level_note(MARKS.examples())`.

- [ ] **Step 1: tests**

```python
def test_prompt_without_level_is_unchanged():
    assert annotate.build_prompt("T", CUES, 5, 2) == annotate.build_prompt("T", CUES, 5, 2, level="")
    # and equals a copy of today's output for these arguments, pasted into the test as a literal

def test_level_block_sits_above_the_lines():
    p = annotate.build_prompt("T", CUES, 5, 2, level="LEVEL")
    assert "LEVEL" in p and p.index("LEVEL") < p.index("字幕行：")

def test_examples_are_the_latest_forty_of_each(tmp_path):    # clock stepped by hand; 45 downs -> 40, newest first
def test_level_note_is_empty_without_marks():                # "" for {"up": [], "down": []}; one line only when one list is empty
def test_stream_passes_the_level_of_the_moment(tmp_path):    # fake annotate records its `level` keyword
```

- [ ] **Step 2:** Run — fail. **Step 3:** Implement. **Step 4:** Whole suite passes.
- [ ] **Step 5:** Commit: `Word marks go into the prompt as examples of the learner's level`.

### Task 6: the local player marks words; the library lists them

**Files:** Modify `web/index.html`

**What it does** (spec §5.2–5.3; look and behaviour of the thumbs copied from `extension/learn/overlay.js` / `overlay.css`):
- Each word-list entry gets the two thumbs, bottom right, filled when set. Click toggles (same mark again takes it back); the click does not jump to the example.
- Keys: `,` marks the lit entry 👍, `.` marks it 👎; `a` / `d` do what `ArrowLeft` / `ArrowRight` do; the arrows stay. Nothing is taken while a modifier is held or the focus is in an input.
- A mark is shown at once and sent to `POST /api/words/vote` with `source` = the video id; on failure the thumb goes back and a short notice says it was not recorded.
- Initial marks come from `votes` in `/api/data/<id>`. A word marked 👎 stays in the list until the page is loaded again.
- Library page: a collapsible "我标过的词" section, from `GET /api/words`, two groups ("值得学", "太简单"), each word with its meaning and a control to take the mark back (vote `null`), which removes the row.

- [ ] **Step 1:** Implement.
- [ ] **Step 2 (manual, in a browser at `http://127.0.0.1:8765/`, server restarted):** the spec's stage-2 checks (§10): mark a word 👎 in a local video — it stays; reload — gone from list and subtitles; the same word is gone in a Netflix episode; take it back under "我标过的词" — reload, it is back. Mouse and `,` `.` both work; marks made on Netflix show here.
- [ ] **Step 3:** Commit: `Local player: mark words as worth learning or too easy; the library lists the marks`.

---

## Stage 3 — Prime Video spike

### Task 7: find out whether Prime can be attached

Throwaway code only; nothing of it is committed except the findings.

- [ ] **Step 1:** Write a scratch extension-side probe (outside the repo, or on a scratch branch that is deleted) that runs on `https://www.amazon.de/*` at `document_start` in the page world and records: the reply of `GetVodPlaybackResources` (keys only, and the subtitle entries: language, type, format, URL host), every subtitle file the player loads, and what changes when another episode starts.
- [ ] **Step 2:** With a title the user already has in progress, muted, answer the spec's open questions (§3 "没有验证的" and §7): English and Chinese subtitles available and readable? file format? does `video.currentTime = t` seek cleanly, twice in a row? do ad breaks shift video time against subtitle time? what identifies a title (the id to use)? which element holds the player (also in fullscreen) and which shows Prime's own subtitles? Does getting a second language require switching the viewer's subtitle setting?
- [ ] **Step 3:** Write the findings into the spec's §3 under a dated heading, remove the probe, commit the spec: `Design: what the Prime Video player gives us`.
- [ ] **Step 4:** Report to the user: attachable or not, and why. If it is, the Prime adapter gets its own plan (`sites/prime/`, `pv` in `background.js` and the manifest, a parser in `subtitles.py` if the format is not TTML). If English subtitles cannot be read or times cannot be matched reliably, stop here, as the spec says.
