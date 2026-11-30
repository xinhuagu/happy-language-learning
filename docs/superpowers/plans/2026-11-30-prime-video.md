# Prime Video Adapter — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** On `amazon.de`, playing a Prime Video title shows the same overlay as on Netflix (English line with highlighted words, Chinese line, word list, keys, marks), fed by the shared learning layer.

**Architecture:** One more site under `extension/sites/prime/`: a page-world script that reads what the player itself loads (the list of subtitle files and the play order) and fetches the English and Chinese subtitle files by their addresses; a small adapter object for the shared controller. The only change to shared code: a site may say that its video clock runs ahead of its subtitles by a fixed number of seconds.

**Tech Stack:** Chrome MV3 extension in plain JavaScript (`node --test <file>`), Python 3.10+ standard library (`uv run --with pytest python -m pytest`).

**Spec:** `docs/superpowers/specs/2026-11-30-shared-learning-layer-and-prime-design.md` — §3 holds everything measured on the real player on 2026-11-30 (both rounds); §2 the three "never" rules; §6.2 the adapter idea. The contract a site must meet is written at the top of `extension/learn/controller.js`.

## Amended while executing

The tasks below are kept as they were written; where they disagree with this note, this note and the code hold.

- **Manifest matches:** only the video paths are registered, `https://www.amazon.de/gp/video/*` and `https://www.amazon.de/-/*/gp/video/*`, not the whole of `amazon.de` (Global Constraints, Task 3).
- **Timeline instead of a fixed shift:** the fixed shift of Task 1 (`contentTime(videoSeconds, shift)`, Task 3's `shift`) was replaced by a timeline with interruptions (Task 6: lead, breaks, length; `HELSite.interrupted()`). Task 6 was added after the first run on the real player showed ad breaks being spliced into the video's own timeline as the playhead reaches them, and a seek across a break stopping playback ("Video Unavailable"). Seeks are now only made inside one stretch between breaks.
- **Which title plays:** `matchReply` (Task 3) was replaced by the sticky `currentTitle`: a title is kept while the same source plays in the same `<video>`, and a new source there is named only by a newer reply.
- **Wrong constraint:** the Global Constraints line saying `Remote` items (ad breaks) take no video time is wrong: they take none until they are spliced in, and then their full length.

## Global Constraints

- Site code `pv`; folders `data/pv-<id>/`; the id is the `titleId` query parameter of the `GetVodPlaybackResources` request (e.g. `amzn1.dv.gti.0e966bc5-aa69-4ee8-a6e1-ee97f3c1dc5c`).
- Only `https://www.amazon.de/*` is registered.
- Never change the viewer's Prime settings: the subtitle switch and language are not touched; subtitle files are fetched by their addresses.
- Any failure leaves Prime exactly as it is: no overlay, Prime's own subtitles visible, at most one unobtrusive notice. A title without English subtitles: nothing happens, silently.
- Nothing is downloaded or stored of the video itself.
- Netflix mode keeps working unchanged; all existing tests keep passing.
- Subtitle time + shift = video time, where shift is the total length of the items that come before the first `Main` item in `intraTitlePlaylist` (6.006 s in the title measured). `Remote` items (ad breaks) take no video time.
- No Claude / AI attribution lines in commit messages. JS tests are run per file.
- Subagents do not use a browser. Everything that needs the real Prime player is done by the controller in Task 5.

## Review Focus

1. A title whose playlist has no `Card` before the first `Main` (shift 0), and one with two — the shift is the sum, never negative (Task 2).
2. English offered both as `Subtitle` and as `Sdh` — `Subtitle` wins; only `Sdh` — it is used; none — `no-english` (Task 2).
3. Two `GetVodPlaybackResources` replies on the page (the episode and the trailer), in either order — the one whose length matches the playing video is used (Task 2).
4. The reply arrives malformed or without `timedTextUrls` (as the trailer's does: `{"error": …}`) — no exception escapes into Prime's page; the answer is `no-english` or `no-player` (Tasks 2, 3).
5. The player is closed and another episode opened without a page load — the overlay goes with the old one and comes back for the new one with the new id (Task 3, checked in Task 5).

---

### Task 1: the controller accepts a clock shift

**Files:** Modify `extension/learn/controller.js`, `extension/learn/core.js`, `extension/learn/core.test.js`

**Interfaces — produces:**
- `HELCore.contentTime(videoSeconds, shift) -> number` = `videoSeconds - (shift || 0)`; `HELCore.videoTime(contentSeconds, shift) -> number` = the inverse.
- A `tracks` reply may carry `shift` (seconds, a finite number ≥ 0; anything else counts as 0). The controller keeps it for the round: everywhere it reads the playhead it uses `contentTime(video.currentTime, shift)`; every seek it asks for sends `videoTime(seconds, shift) * 1000`. Netflix sends no `shift`, so nothing changes there.
- The contract comment at the top of `controller.js` says so.

- [ ] **Step 1:** tests in `core.test.js`: `contentTime(206.006, 6.006)` ≈ 200; `videoTime(200, 6.006)` ≈ 206.006; `contentTime(5, undefined) === 5`; `contentTime(3, 6.006) < 0` (before the card ends there is no line).
- [ ] **Step 2:** run — fail. **Step 3:** implement. **Step 4:** `node --test extension/learn/core.test.js` passes; `node --check` on the changed files.
- [ ] **Step 5:** Commit: `Overlay: a site's video clock may run ahead of its subtitles`.

### Task 2: what to take from Prime's replies (pure logic)

**Files:** Create `extension/sites/prime/tracks.js`, `extension/sites/prime/tracks.test.js`

**Interfaces — produces** global `HELPrime` (also `module.exports`), all pure, none throws on junk input:
- `pickSubtitles(list) -> { en, zh }` — from `subtitleUrls` entries (`{languageCode, type, url, …}`): `en` = an entry whose `languageCode` starts with `en`, `type "Subtitle"` before `"Sdh"`, `en-us` before other English; `zh` = `zh-hans`, else `zh-hant`, else any `zh…`; `null` when there is none. Entries without a string `url` are ignored.
- `shiftSeconds(playlist) -> number` — sum of `(endMs - startMs) / 1000` over the items before the first item of `type "Main"` that have numeric `startMs`/`endMs`; 0 when there is no `Main` or the list is not an array.
- `summarize(reply) -> { durationMs, subtitles, shift } | null` — from a parsed `GetVodPlaybackResources` reply: `vodPlaylistedPlaybackUrls.result.playbackUrls.fullTitleDurationMs` and `.intraTitlePlaylist`, `timedTextUrls.result.subtitleUrls` (or `timedTextUrls.subtitleUrls`); `null` when there is no numeric duration.
- `matchReply(seen, videoSeconds) -> entry | null` — `seen` is `[{ titleId, durationMs, … }]`; the entry whose duration is within 1.5 s of the video's; the latest one when several match.
- `titleId(requestUrl) -> string | null` — the `titleId` query parameter; `null` unless it matches `[A-Za-z0-9_-][A-Za-z0-9._-]{0,79}`.
- `titleFromDocument(documentTitle) -> string` — `"Watch Blade Runner 2099 - Staffel 1 | Prime Video"` → `"Blade Runner 2099 - Staffel 1"`: drop a leading `Watch ` and a trailing ` | Prime Video`; `""` for anything that is not a string.

- [ ] **Step 1:** tests, one per function, with these cases: the 37-entry shape cut down to `en-us/Sdh`, `de-de/Subtitle`, `zh-hans`, `zh-hant` → en is the Sdh one, zh is zh-hans; add `en-gb/Subtitle` → it wins over `en-us/Sdh`; no English → `en: null`; playlist `[Card 0–6006, Main 0–804637, Remote, Main 804637–1881421]` → 6.006; `[Main …]` → 0; two cards 6006 + 4000 → 10.006; `summarize` of `{timedTextUrls: {error: {…}}, vodPlaylistedPlaybackUrls: {result: {playbackUrls: {fullTitleDurationMs: 97000, intraTitlePlaylist: [{type: "Main", startMs: 0, endMs: 97000}]}}}}` → `{durationMs: 97000, subtitles: [], shift: 0}`; `summarize(null)`, `summarize("x")`, `summarize({})` → `null`; `matchReply` with a 97 s and a 3756.006 s entry and video 3756 → the long one, in both orders; no match → `null`; `titleId` for a URL with and without the parameter and with `titleId=../x`; `titleFromDocument`.
- [ ] **Step 2:** run — fail. **Step 3:** implement. **Step 4:** passes.
- [ ] **Step 5:** Commit: `Prime Video: which subtitle files to take and how far the clock is shifted`.

### Task 3: the Prime page script and adapter

**Files:** Create `extension/sites/prime/page.js`, `extension/sites/prime/site.js`, `extension/sites/prime/site.css`; modify `extension/manifest.json`, `extension/background.js`

**What it does**
- `page.js` (page world, `document_start`, after `sites/prime/tracks.js`), never lets an error of its own reach Prime:
  - wraps `window.fetch` and `XMLHttpRequest` as `sites/netflix/page.js` wraps XHR; for a response whose request path ends in `/GetVodPlaybackResources` it parses the JSON, and keeps `{ titleId: HELPrime.titleId(url), at, ...HELPrime.summarize(reply) }` in a short list (latest 8). The response handed to Prime is untouched (read a clone).
  - `player()`: the element `#dv-web-player` when it has the class `dv-player-fullscreen`, and inside it the `<video>` with the longest duration; "something is playing" means both exist and the duration is a finite number above 0.
  - every 500 ms: the playing title = `HELPrime.matchReply(list, video.duration)`'s `titleId` while something is playing, else `null`; when it changes, post `{ hel: "page", event: "movie", movieId }` (the same message shape as Netflix).
  - `tracks`: wait up to 15 s for something playing and a matching reply (`no-player` otherwise); `pickSubtitles`; no English → `no-english`; fetch the English file and, when there is one, the Chinese file by their addresses (8 s each; a failed Chinese fetch is not an error); answer `{ ok: true, movieId: titleId, title, en, zh, shift }`. `title` = `HELPrime.titleFromDocument(document.title)`.
  - `movie` → `{ ok: true, movieId }`; `seek { ms, play }` → set `video.currentTime = ms / 1000`, `play()` when asked → `{ ok }`.
  - It never calls anything that changes the player's subtitle or audio selection.
- `site.js`: `HELSite = { site: "pv", watching: () => the player element as above exists, container: () => that element, video: () => that video }`.
- `site.css`: `html.hel-on .atvwebplayersdk-captions-text { display: none !important; }`.
- `manifest.json`: two more content-script entries for `https://www.amazon.de/*`, mirroring the Netflix ones (`sites/prime/tracks.js` + `sites/prime/page.js` in the page world at `document_start`; `learn/core.js`, `learn/overlay.js`, `sites/prime/site.js`, `learn/controller.js` with `learn/overlay.css`, `sites/prime/site.css` at `document_idle`); the description names Prime Video too; version `0.5.0`.
- `background.js` `SITES`: add `{ origin: "https://www.amazon.de/", watch: url => /^https:\/\/www\.amazon\.de\/(-\/[a-z]{2}\/)?gp\/video\//.test(url) }` (the player opens over the detail page without changing the address, so every video page counts).

- [ ] **Step 1:** implement.
- [ ] **Step 2:** `node --check` on every `.js` under `extension/`; every path named in `manifest.json` exists; both Netflix test files and `sites/prime/tracks.test.js` pass; `grep -rn -i "prime\|amazon" extension/learn` prints nothing.
- [ ] **Step 3:** Commit: `Prime Video: the overlay on amazon.de`.

### Task 4: the server takes Prime's subtitle files

**Files:** Modify `tests/test_subtitles.py`, `tests/test_learning.py`, `tests/test_stream_http.py`; `subtitles.py` / `learning.py` only if a test fails

- [ ] **Step 1:** tests with Prime-shaped input:

```python
PRIME = '''<?xml version="1.0" encoding="utf-8"?>
<tt xmlns="http://www.w3.org/ns/ttml" xmlns:tts="http://www.w3.org/ns/ttml#styling" ttp:version="2"
    xmlns:ttm="http://www.w3.org/ns/ttml#metadata" xmlns:ttp="http://www.w3.org/ns/ttml#parameter" xml:lang="en-US">
<head><styling><style xml:id="s0" tts:fontStyle="italic"></style></styling></head><body><div>
<p begin="00:00:02.128" end="00:00:04.130" region="r0">[grand atmospheric music builds]</p>
<p begin="00:01:13.115" end="00:01:16.786" region="r0">[salesman] <span style="s0">The president of our company,</span><br /><span style="s0">Mr. Tyrell, has authorized us</span></p>
</div></body></tt>'''

def test_parse_ttml_reads_clock_times_spans_and_breaks():
    assert subtitles.parse_ttml(PRIME) == [
        {"s": 2.13, "e": 4.13, "text": "[grand atmospheric music builds]"},
        {"s": 73.11, "e": 76.79, "text": "[salesman] The president of our company, Mr. Tyrell, has authorized us"}]

def test_english_cues_drop_a_speaker_tag_with_the_sound_descriptions():
    # of the two lines above only the second stays, and its words start at "The"

def test_a_prime_title_is_opened_and_synced(server):
    # site "pv", id "amzn1.dv.gti.0e966bc5-aa69-4ee8-a6e1-ee97f3c1dc5c", en=PRIME, zh=None -> 200; a folder pv-amzn1.dv.gti.… exists
```

- [ ] **Step 2:** run; fix the parser only where a test shows it wrong. **Step 3:** whole suite passes.
- [ ] **Step 4:** Commit: `Prime Video's subtitle files are read like any other`.

### Task 5: on the real player (controller, in the user's browser)

- [ ] **Step 1:** restart the local server, reload the extension, open the title used in the spec's measurements on `amazon.de` with Prime's subtitles off. Check: overlay appears without touching the subtitle switch; the English line matches what is spoken (the shift is right) at three places far apart, one of them after the first ad-break position (13:24 of content); Chinese line shows Prime's Chinese until the translation arrives; word list fills; keys R A D C L H `,` `.`; a word marked here shows as marked on Netflix; H off shows Prime as it was.
- [ ] **Step 2:** the three things the spec lists as unverified: what happens while an ad plays (if the overlay shows stale lines over an ad, hide it while the content video is paused by the player and no line is current — decide from what is seen and record it); next episode / another episode without a page load (Review Focus 5); a title with different play order if one is at hand.
- [ ] **Step 3:** fix what the checks show (each fix with a test where the logic is pure), write what was seen into the spec's §3, and re-run the Netflix check of the previous plan (one episode: lines, list, marks, keys).
- [ ] **Step 4:** Commit the spec and any fixes.
